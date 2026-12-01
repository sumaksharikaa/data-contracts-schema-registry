"""Generates docs/CATALOG.md: one page listing every data product, its owner, consumers, SLA,
fields, types and PII classification. Regenerated in CI so it can't drift from the contracts."""

from __future__ import annotations

from typing import Any

from datacontracts.model import Contract


def _type(t: Any) -> str:
    if isinstance(t, list):
        return " \\| ".join(_type(x) for x in t)
    if isinstance(t, dict):
        if t.get("logicalType"):
            return t["logicalType"]
        if t["type"] == "enum":
            return "enum(" + ", ".join(t["symbols"]) + ")"
        if t["type"] in ("array", "map"):
            return f"{t['type']}<{_type(t.get('items', t.get('values')))}>"
        return t.get("name", t["type"])
    return str(t)


def render(contracts: dict[str, list[Contract]]) -> str:
    lines = [
        "# Data contract catalog",
        "",
        "Generated from `contracts/` by `python -m datacontracts catalog`. Do not edit by hand.",
        "",
        "| Subject | Latest | Owner | Mode | Freshness | Consumers |",
        "|---|---|---|---|---|---|",
    ]
    for subject, versions in sorted(contracts.items()):
        c = versions[-1]
        lines.append(
            f"| [{subject}](#{subject.replace('.', '')}) | v{c.version} | {c.owner.get('team')} | "
            f"{c.compatibility} | {c.sla.get('freshness_minutes')} min | {', '.join(c.consumers)} |"
        )
    for subject, versions in sorted(contracts.items()):
        c = versions[-1]
        lines += [
            "",
            f"## {subject}",
            "",
            " ".join(c.description.split()),
            "",
            f"- **Owner:** {c.owner.get('team')} ({c.owner.get('email')})",
            f"- **Versions:** {', '.join(f'v{v.version} ({v.status})' for v in versions)}",
            f"- **SLA:** new data within {c.sla.get('freshness_minutes')} minutes, "
            f"at least {c.sla.get('min_daily_records')} records a day",
            "",
            "| Field | Type | PII | Rules |",
            "|---|---|---|---|",
        ]
        rules: dict[str, list[str]] = {}
        for r in c.quality:
            detail = ", ".join(f"{k}={v}" for k, v in r.items() if k not in ("field", "rule"))
            rules.setdefault(r["field"], []).append(f"{r['rule']} {detail}".strip().replace("|", "\\|"))
        for f in c.schema["fields"]:
            pii = c.pii.get(f["name"], "")
            lines.append(f"| `{f['name']}` | {_type(f['type'])} | {pii} | {'; '.join(rules.get(f['name'], []))} |")
    return "\n".join(lines) + "\n"
