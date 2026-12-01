"""Record-level enforcement: a record must match the schema AND the contract's quality rules."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from fastavro.validation import ValidationError, validate

from datacontracts.model import Contract


@lru_cache(maxsize=256)
def _regex(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def rule_violations(record: dict[str, Any], rules: list[dict[str, Any]]) -> list[str]:
    out = []
    for r in rules:
        name, kind = r["field"], r["rule"]
        value = record.get(name)
        if kind == "not_null":
            if value is None:
                out.append(f"{name}: must not be null")
            continue
        if value is None:  # other rules apply to present values; nullability is the schema's job
            continue
        if kind == "regex" and not _regex(r["pattern"]).search(str(value)):
            out.append(f"{name}: {value!r} does not match {r['pattern']}")
        elif kind == "range":
            if ("min" in r and value < r["min"]) or ("max" in r and value > r["max"]):
                out.append(f"{name}: {value} outside [{r.get('min', '-inf')}, {r.get('max', 'inf')}]")
        elif kind == "allowed" and value not in r["values"]:
            out.append(f"{name}: {value!r} not in allowed values")
        elif kind == "max_length" and len(str(value)) > r["max"]:
            out.append(f"{name}: longer than {r['max']} characters")
    return out


def violations(record: dict[str, Any], contract: Contract) -> list[str]:
    """Empty list = the record honours the contract."""
    try:
        validate(record, contract.parsed_schema(), raise_errors=True)
    except ValidationError as exc:
        return [f"schema: {e}" for e in exc.errors] or ["schema: record does not match"]
    return rule_violations(record, contract.quality)
