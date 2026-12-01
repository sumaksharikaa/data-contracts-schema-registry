from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from compat_corpus import ID, rec
from datacontracts import serde
from datacontracts.catalog import render
from datacontracts.gate import gate
from datacontracts.model import Contract, lint, load_contracts
from datacontracts.privacy import mask, pseudonymize
from datacontracts.quality import rule_violations, violations
from datacontracts.registry import IncompatibleSchemaError, LocalRegistry
from datacontracts.sla import check_sla

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
NOW = datetime(2025, 6, 1, 12, tzinfo=UTC)


@pytest.fixture
def contracts():
    return load_contracts(CONTRACTS)


@pytest.fixture
def payment(contracts):
    return contracts["payments.payment_initiated"][1]


def good_payment(**over):
    r = {
        "payment_id": "PAY-0000000001",
        "account_id": "ACC0000001",
        "amount_cents": 1250,
        "fee_cents": 0,
        "currency": "USD",
        "channel": "API",
        "initiated_at": NOW,
        "merchant_category": "5411",
    }
    r.update(over)
    return r


# ------------------------------------------------------------------ registry
def test_registry_ids_versions_and_idempotence(tmp_path):
    reg = LocalRegistry(tmp_path / "r.json")
    reg.set_compatibility("s", "BACKWARD")
    a = reg.register("s", rec(ID))
    assert reg.register("s", rec(ID)) == a  # same schema, same id, no new version
    b = reg.register("s", rec(ID, {"name": "x", "type": "int", "default": 0}))
    assert b != a and [v["version"] for v in reg.versions("s")] == [1, 2]
    assert LocalRegistry(tmp_path / "r.json").schema_by_id(b)["fields"][1]["name"] == "x"  # persisted


def test_registry_refuses_incompatible_and_shares_ids_across_subjects(tmp_path):
    reg = LocalRegistry(tmp_path / "r.json")
    reg.set_compatibility("s", "BACKWARD")
    reg.register("s", rec(ID))
    ok, msgs = reg.is_compatible("s", rec(ID, {"name": "x", "type": "int"}))
    assert not ok and "no default" in msgs[0]
    with pytest.raises(IncompatibleSchemaError):
        reg.register("s", rec(ID, {"name": "x", "type": "int"}))
    assert reg.register("other", rec(ID)) == reg.register("s", rec(ID))  # one id per distinct schema


def test_schemas_differing_only_in_defaults_get_different_ids(tmp_path):
    # Regression: Avro's Parsing Canonical Form drops defaults, so using it as the identity key
    # made {x: int, default 1} reuse the id of {x: int}, losing the default (caught by the
    # Confluent parity check in CI).
    reg = LocalRegistry(tmp_path / "r.json")
    plain = rec(ID, {"name": "x", "type": "int"})
    with_default = rec(ID, {"name": "x", "type": "int", "default": 1})
    a, b = reg.register("one", plain), reg.register("two", with_default)
    assert a != b
    assert reg.schema_by_id(b)["fields"][1]["default"] == 1
    reg.set_compatibility("two", "FULL")
    assert reg.is_compatible("two", rec(ID)) == (True, [])


# ------------------------------------------------------------------ wire format
def test_wire_format_round_trip_and_schema_resolution(contracts):
    v1, v2 = contracts["payments.payment_initiated"]
    msg = serde.encode(42, v2.schema, good_payment())
    assert msg[0] == 0 and serde.schema_id_of(msg) == 42
    as_v1 = serde.decode(msg, v2.schema, v1.schema)
    assert as_v1["channel"] == "UNKNOWN" and "merchant_category" not in as_v1  # v1 consumer view
    old = serde.encode(7, v1.schema, {k: v for k, v in good_payment(channel="WEB").items() if k != "merchant_category"})
    assert serde.decode(old, v1.schema, v2.schema)["merchant_category"] is None  # v2 consumer reading v1 data
    with pytest.raises(ValueError):
        serde.schema_id_of(b"\x01" + msg[1:])


# ------------------------------------------------------------------ enforcement
def test_quality_and_schema_violations(payment):
    assert violations(good_payment(), payment) == []
    assert any("amount_cents" in v for v in violations(good_payment(amount_cents=-5), payment))
    assert any("payment_id" in v for v in violations(good_payment(payment_id="pay_1"), payment))
    assert violations(good_payment(currency="JPY"), payment)[0].startswith("schema:")
    missing = good_payment()
    del missing["account_id"]
    assert violations(missing, payment)[0].startswith("schema:")


def test_rules_skip_nulls_unless_not_null():
    rules = [
        {"field": "a", "rule": "regex", "pattern": "^x$"},
        {"field": "b", "rule": "not_null"},
        {"field": "c", "rule": "max_length", "max": 3},
        {"field": "d", "rule": "allowed", "values": [1, 2]},
    ]
    assert rule_violations({"a": None, "b": None, "c": "abcd", "d": 3}, rules) == [
        "b: must not be null",
        "c: longer than 3 characters",
        "d: 3 not in allowed values",
    ]


def test_masking_by_role(contracts):
    c = contracts["customers.profile_updated"][0]
    r = {
        "customer_id": "CUS0000001",
        "email": "a@example.com",
        "phone": None,
        "city": "Austin",
        "state": "TX",
        "marketing_opt_in": True,
        "updated_at": NOW,
    }
    assert mask(r, c, "pii") == r
    analytics = mask(r, c, "analytics")
    assert analytics["email"] == pseudonymize("a@example.com") and analytics["city"] == "Austin"
    assert analytics["phone"] is None  # nulls stay null
    public = mask(r, c, "public")
    assert public["city"] is None and public["email"].startswith("h_")
    with pytest.raises(ValueError):
        mask(r, c, "admin")


# ------------------------------------------------------------------ lint
def test_repo_contracts_lint_clean(contracts):
    assert [i for vs in contracts.values() for c in vs for i in lint(c)] == []


def test_lint_catches_unclassified_pii_and_bad_rules(payment):
    c = Contract(
        **{
            **payment.__dict__,
            "path": None,
            "owner": {},
            "consumers": [],
            "schema": {**payment.schema, "fields": payment.schema["fields"] + [{"name": "email", "type": "string"}]},
            "quality": payment.quality + [{"field": "nope", "rule": "regex", "pattern": "x"}],
            "sla": {},
        }
    )
    issues = "\n".join(lint(c))
    for needle in (
        "owner team and email",
        "list the consumers",
        "'email' looks like personal data",
        "unknown field 'nope'",
        "sla.freshness_minutes",
    ):
        assert needle in issues


# ------------------------------------------------------------------ gate
def _copy(tmp_path, name="head"):
    dest = tmp_path / name
    shutil.copytree(CONTRACTS, dest)
    return dest


def test_gate_accepts_repo_and_compatible_new_version(tmp_path):
    assert [f for f in gate(tmp_path / "none", CONTRACTS) if f.level == "error"] == []
    head = _copy(tmp_path)
    v3 = (CONTRACTS / "payments.payment_initiated" / "v2.yaml").read_text().replace("version: 2", "version: 3")
    v3 = v3.replace(
        'merchant_category, type: ["null", string], default: null',
        'merchant_category, type: ["null", string], default: null}\n    - {name: note, type: ["null", string], default: null',
    )
    (head / "payments.payment_initiated" / "v3.yaml").write_text(v3)
    assert [f.message for f in gate(CONTRACTS, head) if f.level == "error"] == []


def test_gate_blocks_breaking_edited_deleted_and_gapped(tmp_path):
    head = _copy(tmp_path)
    shutil.copy(ROOT / "proposals" / "payments.payment_initiated" / "v3.yaml", head / "payments.payment_initiated")
    msgs = [f.message for f in gate(CONTRACTS, head) if f.level == "error"]
    assert any("acct_id" in m for m in msgs) and any("fee_cents" in m for m in msgs)
    assert any("GBP" in m for m in msgs)

    head = _copy(tmp_path, "h2")
    (head / "customers.profile_updated" / "v1.yaml").unlink()
    assert any("was deleted" in f.message for f in gate(CONTRACTS, head))

    head = _copy(tmp_path, "h3")
    p = head / "payments.payment_initiated" / "v1.yaml"
    p.write_text(p.read_text().replace("Amount in minor units", "Amount in cents"))
    assert any("was modified" in f.message for f in gate(CONTRACTS, head))

    head = _copy(tmp_path, "h4")
    (head / "payments.payment_initiated" / "v2.yaml").rename(head / "payments.payment_initiated" / "v9.yaml")
    p = head / "payments.payment_initiated" / "v9.yaml"
    p.write_text(p.read_text().replace("version: 2", "version: 9"))
    assert any("without gaps" in f.message for f in gate(tmp_path / "none", head))


def test_gate_annotations_are_github_format(tmp_path):
    head = _copy(tmp_path)
    shutil.copy(ROOT / "proposals" / "payments.payment_initiated" / "v3.yaml", head / "payments.payment_initiated")
    f = next(f for f in gate(CONTRACTS, head) if f.level == "error")
    assert f.annotation().startswith("::error file=contracts/payments.payment_initiated/v3.yaml::")


# ------------------------------------------------------------------ SLA + catalog
def test_sla(payment):
    rows = [{"initiated_at": NOW - timedelta(minutes=5)}] * 600
    ok = check_sla(payment, rows, NOW)
    assert ok["fresh"] and ok["volume_ok"] and not ok["breached"]
    late = check_sla(payment, [{"initiated_at": NOW - timedelta(hours=2)}] * 600, NOW)
    assert not late["fresh"] and late["breached"]
    thin = check_sla(payment, rows[:10], NOW)
    assert not thin["volume_ok"]
    assert check_sla(payment, [], NOW)["breached"]


def test_catalog_lists_owners_pii_and_rules(contracts):
    md = render(contracts)
    assert "| `email` | string | direct |" in md
    assert "payments-platform" in md and "FULL_TRANSITIVE" in md
    assert "regex pattern=^PAY-[0-9]10$" not in md  # braces in patterns survive
    assert "^PAY-[0-9]{10}$" in md
