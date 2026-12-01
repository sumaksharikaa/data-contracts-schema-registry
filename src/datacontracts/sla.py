"""Freshness and volume SLAs, checked against what actually landed on each topic."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from datacontracts.model import Contract


def event_time_field(contract: Contract) -> str | None:
    for f in contract.schema["fields"]:
        t = f["type"]
        if isinstance(t, dict) and t.get("logicalType") in ("timestamp-millis", "timestamp-micros"):
            return f["name"]
    return None


def check_sla(contract: Contract, records: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    ts_field = event_time_field(contract)
    times = [r[ts_field] for r in records if ts_field and r.get(ts_field) is not None]
    latest = max(times) if times else None
    last_day = sum(1 for t in times if t > now - timedelta(days=1))
    lag_min = round((now - latest).total_seconds() / 60, 1) if latest else None
    fresh_ok = lag_min is not None and lag_min <= contract.sla["freshness_minutes"]
    volume_ok = last_day >= contract.sla["min_daily_records"]
    return {
        "subject": contract.subject,
        "owner": contract.owner.get("email"),
        "latest_event": latest.isoformat() if latest else None,
        "lag_minutes": lag_min,
        "freshness_limit_minutes": contract.sla["freshness_minutes"],
        "records_last_24h": last_day,
        "min_daily_records": contract.sla["min_daily_records"],
        "fresh": fresh_ok,
        "volume_ok": volume_ok,
        "breached": not (fresh_ok and volume_ok),
    }
