"""Synthetic events for the two data products, with a share of contract-breaking records."""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

STATES = ["AL", "AZ", "CA", "CO", "FL", "GA", "IL", "MA", "NC", "NY", "TX", "WA"]
CITIES = ["Charlotte", "Atlanta", "Austin", "Denver", "Seattle", "Chicago", "Boston", "Phoenix"]


def payments(n: int, version: int, now: datetime, seed: int = 1, bad_share: float = 0.03) -> list[dict[str, Any]]:
    rng = random.Random(seed + version)
    channels = ["WEB", "MOBILE", "BRANCH"] + (["API"] if version >= 2 else [])
    out = []
    for i in range(n):
        r: dict[str, Any] = {
            "payment_id": f"PAY-{version}{i:09d}",
            "account_id": f"ACC{rng.randint(1, 9_999_999):07d}",
            "amount_cents": rng.randint(100, 2_500_000),
            "fee_cents": rng.choice([0, 0, 25, 150]),
            "currency": rng.choice(["USD", "USD", "USD", "EUR", "GBP"]),
            "channel": rng.choice(channels),
            "initiated_at": now - timedelta(minutes=rng.randint(1, 720)),
        }
        if version >= 2:
            r["merchant_category"] = rng.choice([None, "5411", "5812", "4111"])
        if rng.random() < bad_share:
            r = _break_payment(r, rng)
        out.append(r)
    return out


def _break_payment(r: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    kind = rng.choice(["negative_amount", "bad_id", "unknown_currency", "missing_field"])
    r = dict(r)
    if kind == "negative_amount":
        r["amount_cents"] = -abs(r["amount_cents"])
    elif kind == "bad_id":
        r["payment_id"] = "pay_" + r["payment_id"][4:]
    elif kind == "unknown_currency":
        r["currency"] = "JPY"
    else:
        del r["account_id"]
    return r


def profiles(
    n: int, now: datetime, seed: int = 2, bad_share: float = 0.05, age: timedelta = timedelta(0)
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        r: dict[str, Any] = {
            "customer_id": f"CUS{i:07d}",
            "email": f"customer{i}@example.com",
            "phone": rng.choice([None, f"+1704555{i % 10000:04d}"]),
            "city": rng.choice(CITIES),
            "state": rng.choice(STATES),
            "marketing_opt_in": rng.random() < 0.4,
            "updated_at": now - age - timedelta(minutes=rng.randint(1, 600)),
        }
        if rng.random() < bad_share:
            r["email"] = r["email"].replace("@", " at ")
        out.append(r)
    return out
