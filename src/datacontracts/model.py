"""Data contracts: loading and linting.

A contract is a YAML file per version (contracts/<subject>/v<N>.yaml) holding the Avro schema
plus everything a schema alone can't say: who owns the data, who depends on it, which fields
are personal data, quality rules, and freshness/volume SLAs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fastavro
import yaml

from datacontracts.compat import MODES

PII_LEVELS = {"direct", "quasi", "sensitive"}
RULES = {"regex", "range", "allowed", "not_null", "max_length"}
# Field names that are almost always personal data: they must carry a classification.
LIKELY_PII = re.compile(r"(^|_)(email|phone|ssn|tax_id|dob|birth|address|first_name|last_name|full_name|ip)($|_)")


@dataclass
class Contract:
    subject: str
    version: int
    status: str
    description: str
    owner: dict[str, str]
    compatibility: str
    consumers: list[str]
    schema: dict[str, Any]
    pii: dict[str, str] = field(default_factory=dict)
    quality: list[dict[str, Any]] = field(default_factory=list)
    sla: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None

    @property
    def field_names(self) -> list[str]:
        return [f["name"] for f in self.schema.get("fields", [])]

    def parsed_schema(self) -> dict[str, Any]:
        return fastavro.parse_schema(json.loads(json.dumps(self.schema)), _write_hint=False)

    @classmethod
    def from_file(cls, path: Path) -> Contract:
        raw = yaml.safe_load(path.read_text())
        return cls(
            subject=raw["subject"],
            version=int(raw["version"]),
            status=raw.get("status", "active"),
            description=raw.get("description", ""),
            owner=raw.get("owner") or {},
            compatibility=str(raw.get("compatibility", "BACKWARD")).upper(),
            consumers=raw.get("consumers") or [],
            schema=raw["schema"],
            pii=raw.get("pii") or {},
            quality=raw.get("quality") or [],
            sla=raw.get("sla") or {},
            path=path,
        )


def load_contracts(root: Path) -> dict[str, list[Contract]]:
    """{subject: [v1, v2, ...]} from a contracts directory."""
    out: dict[str, list[Contract]] = {}
    if not root.exists():
        return out
    for path in sorted(root.glob("*/v*.yaml")):
        c = Contract.from_file(path)
        out.setdefault(c.subject, []).append(c)
    for versions in out.values():
        versions.sort(key=lambda c: c.version)
    return out


def latest(contracts: dict[str, list[Contract]], subject: str) -> Contract:
    return contracts[subject][-1]


def lint(c: Contract) -> list[str]:
    """Problems that should block a contract regardless of compatibility."""
    issues: list[str] = []
    where = f"{c.subject} v{c.version}"
    if c.path is not None:
        if c.path.parent.name != c.subject:
            issues.append(f"{where}: folder {c.path.parent.name!r} does not match subject")
        if c.path.stem != f"v{c.version}":
            issues.append(f"{where}: file {c.path.name!r} does not match version")
    if not c.owner.get("team") or not c.owner.get("email"):
        issues.append(f"{where}: owner team and email are required")
    if c.compatibility not in MODES:
        issues.append(f"{where}: unknown compatibility mode {c.compatibility}")
    if not c.consumers:
        issues.append(f"{where}: list the consumers so owners know who a change affects")
    if c.status not in ("active", "deprecated"):
        issues.append(f"{where}: status must be active or deprecated")
    try:
        c.parsed_schema()
    except Exception as exc:  # noqa: BLE001 - any parse failure is a lint error
        issues.append(f"{where}: schema does not parse: {exc}")
        return issues
    names = set(c.field_names)
    for fname, level in c.pii.items():
        if fname not in names:
            issues.append(f"{where}: pii field {fname!r} is not in the schema")
        if level not in PII_LEVELS:
            issues.append(f"{where}: pii level for {fname!r} must be one of {sorted(PII_LEVELS)}")
    for fname in names:
        if LIKELY_PII.search(fname) and fname not in c.pii:
            issues.append(f"{where}: field {fname!r} looks like personal data but has no pii classification")
    for rule in c.quality:
        if rule.get("field") not in names:
            issues.append(f"{where}: quality rule on unknown field {rule.get('field')!r}")
        if rule.get("rule") not in RULES:
            issues.append(f"{where}: unknown quality rule {rule.get('rule')!r}")
    for key in ("freshness_minutes", "min_daily_records"):
        if key not in c.sla:
            issues.append(f"{where}: sla.{key} is required")
    return issues
