"""End-to-end scenario for the data-contract platform.

python scripts/run_e2e.py                      # local registry + file topics
SCHEMA_REGISTRY_URL=http://localhost:8081 KAFKA_BOOTSTRAP_SERVERS=localhost:9092 python scripts/run_e2e.py
                                               # Confluent Schema Registry + Kafka (docker compose / CI)
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from datacontracts.catalog import render  # noqa: E402
from datacontracts.gate import gate  # noqa: E402
from datacontracts.model import Contract, lint, load_contracts  # noqa: E402
from datacontracts.pipeline import ContractConsumer, ContractProducer, FileTopic, KafkaTopic  # noqa: E402
from datacontracts.quality import rule_violations  # noqa: E402
from datacontracts.registry import ConfluentRegistry, IncompatibleSchemaError, LocalRegistry  # noqa: E402
from datacontracts.simulate import payments, profiles  # noqa: E402
from datacontracts.sla import check_sla  # noqa: E402

FAILURES: list[str] = []


def expect(name: str, actual, expected) -> None:
    ok = actual == expected
    print(f"  [{'ok' if ok else 'FAIL'}] {name}: {actual!r}" + ("" if ok else f" (expected {expected!r})"))
    if not ok:
        FAILURES.append(name)


def main() -> None:
    data = Path(tempfile.mkdtemp(prefix="contracts-e2e-"))
    url, bootstrap = os.environ.get("SCHEMA_REGISTRY_URL"), os.environ.get("KAFKA_BOOTSTRAP_SERVERS")
    run = uuid.uuid4().hex[:6]  # fresh subjects/topics per run against a shared registry
    reg = ConfluentRegistry(url) if url else LocalRegistry(data / "registry.json")
    print(
        f"registry: {'Confluent ' + url if url else 'local'} | topics: {'Kafka ' + bootstrap if bootstrap else 'files'}"
    )

    contracts = load_contracts(ROOT / "contracts")
    pay = contracts["payments.payment_initiated"]
    cust = contracts["customers.profile_updated"][0]

    def topic(name: str):
        return KafkaTopic(bootstrap, f"{name}-{run}") if bootstrap else FileTopic(data / "topics", name)

    now = datetime.now(UTC).replace(microsecond=0)

    # ------------------------------------------------------------ governance
    print("\ngovernance")
    expect("all contracts pass lint", sum(len(lint(c)) for vs in contracts.values() for c in vs), 0)
    empty = data / "empty"
    empty.mkdir()
    expect(
        "gate passes the repo's contracts",
        [f.message for f in gate(empty, ROOT / "contracts") if f.level == "error"],
        [],
    )

    if url:  # isolate this run's subjects in the shared registry (after lint, which checks folder names)
        for c in pay + [cust]:
            c.subject = f"{c.subject}-{run}"

    # ------------------------------------------------------------ produce v1 then v2
    print("\nproducers")
    t_pay = topic("payments.payment_initiated")
    p1 = ContractProducer(reg, pay[0], t_pay, data / "quarantine.jsonl")
    sent1 = payments(1000, 1, now)
    for r in sent1:
        p1.send(r, key=r.get("account_id"))
    p1.flush()
    p2 = ContractProducer(reg, pay[1], t_pay, data / "quarantine.jsonl")
    sent2 = payments(1000, 2, now, seed=7)
    for r in sent2:
        p2.send(r, key=r.get("account_id"))
    p2.flush()
    expect("v2 registered as a new schema id", p2.schema_id != p1.schema_id, True)
    quarantined = p1.stats["quarantined"] + p2.stats["quarantined"]
    expect(
        "every record either published or quarantined",
        p1.stats["published"] + p2.stats["published"] + quarantined,
        len(sent1) + len(sent2),
    )
    expect("bad records stopped at the source", quarantined > 0, True)
    print(f"  published {p1.stats['published']} (v1) + {p2.stats['published']} (v2), quarantined {quarantined}")

    v3 = Contract.from_file(ROOT / "proposals" / "payments.payment_initiated" / "v3.yaml")
    try:
        reg.register(pay[0].subject, v3.schema)
        rejected = False
    except IncompatibleSchemaError:
        rejected = True
    expect("registry refuses the breaking v3", rejected, True)

    # ------------------------------------------------------------ consumers on different versions
    print("\nconsumers")
    old = ContractConsumer(reg, pay[0], t_pay)
    rows_v1 = list(old)
    new = ContractConsumer(reg, pay[1], t_pay)
    rows_v2 = list(new)
    published = p1.stats["published"] + p2.stats["published"]
    expect("v1 consumer reads every message", len(rows_v1), published)
    expect("v2 consumer reads every message", len(rows_v2), published)
    expect("v1 consumer sees API payments as UNKNOWN (enum default)", sum(r["channel"] == "API" for r in rows_v1), 0)
    api_in_v2 = sum(r["channel"] == "API" for r in rows_v2)
    expect("...which v2 consumers see as API", api_in_v2 > 0, True)
    expect("v1 consumer never sees the new field", any("merchant_category" in r for r in rows_v1), False)
    expect(
        "v2 consumer reads v1 data with the default",
        sum(r["merchant_category"] is None for r in rows_v2) >= p1.stats["published"],
        True,
    )
    expect("nothing published breaks a quality rule", sum(len(rule_violations(r, pay[1].quality)) for r in rows_v2), 0)

    # ------------------------------------------------------------ PII
    print("\nprivacy")
    t_cust = topic("customers.profile_updated")
    pc = ContractProducer(reg, cust, t_cust, data / "quarantine.jsonl")
    for r in profiles(300, now, age=timedelta(days=3)):
        pc.send(r, key=r["customer_id"])
    pc.flush()
    raw = list(ContractConsumer(reg, cust, t_cust, role="pii"))
    analyst = list(ContractConsumer(reg, cust, t_cust, role="analytics"))
    public = list(ContractConsumer(reg, cust, t_cust, role="public"))
    expect("pii role sees real emails", all("@" in r["email"] for r in raw), True)
    expect("analytics role sees hashed emails", all(r["email"].startswith("h_") for r in analyst), True)
    expect(
        "hashes still join (same input, same hash)", len({r["email"] for r in analyst}), len({r["email"] for r in raw})
    )
    expect("analytics keeps city, public drops it", (analyst[0]["city"] is not None, public[0]["city"]), (True, None))

    # ------------------------------------------------------------ SLAs
    print("\nSLAs")
    pay_sla = check_sla(pay[1], rows_v2, now)
    cust_sla = check_sla(cust, raw, now)
    expect("payments within SLA", pay_sla["breached"], False)
    expect(
        "customer profiles breach freshness (feed 3 days late)",
        (cust_sla["fresh"], cust_sla["breached"]),
        (False, True),
    )
    print(
        f"  payments lag {pay_sla['lag_minutes']} min, {pay_sla['records_last_24h']} records/24h | "
        f"profiles lag {cust_sla['lag_minutes']} min"
    )

    # ------------------------------------------------------------ the CI gate on proposed changes
    print("\ncontract gate")
    head = data / "head"
    shutil.copytree(ROOT / "contracts", head)
    shutil.copy(ROOT / "proposals" / "payments.payment_initiated" / "v3.yaml", head / "payments.payment_initiated")
    errors = [f.message for f in gate(ROOT / "contracts", head) if f.level == "error"]
    expect("breaking v3 blocked with 3 distinct problems", len({e.split(": ", 2)[-1] for e in errors}) >= 3, True)
    for e in sorted(set(errors))[:4]:
        print(f"    {e}")

    head2 = data / "head2"
    shutil.copytree(ROOT / "contracts", head2)
    v1 = head2 / "payments.payment_initiated" / "v1.yaml"
    v1.write_text(v1.read_text().replace("fee_cents, type: int", "fee_cents, type: long"))
    expect(
        "editing a published version is blocked",
        any("was modified" in f.message for f in gate(ROOT / "contracts", head2)),
        True,
    )
    v1.write_text(
        (ROOT / "contracts" / "payments.payment_initiated" / "v1.yaml")
        .read_text()
        .replace("status: active", "status: deprecated")
    )
    expect(
        "deprecating a published version is allowed",
        [f.message for f in gate(ROOT / "contracts", head2) if f.level == "error"],
        [],
    )

    catalog = render(contracts)
    expect("catalog documents every subject", all(s in catalog for s in contracts), True)

    if FAILURES:
        raise SystemExit(f"\nE2E FAILED: {FAILURES}")
    print("\nALL EXPECTATIONS MET")


if __name__ == "__main__":
    main()
