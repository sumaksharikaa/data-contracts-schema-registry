"""PII handling driven by the contract's field classifications.

direct     identifies a person on its own (email, phone): consumers without PII access get a
           keyed hash, which still joins and counts distinct people, but can't be reversed
quasi      identifying in combination (city, state): kept for analytics, dropped for 'public'
sensitive  never leaves the producer's domain without explicit access: redacted
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any

from datacontracts.model import Contract

ACCESS = {"pii": {"direct", "quasi", "sensitive"}, "analytics": {"quasi"}, "public": set()}


def _key() -> bytes:
    return os.environ.get("PII_HASH_KEY", "local-dev-key-change-me").encode()


def pseudonymize(value: Any) -> str:
    return "h_" + hmac.new(_key(), str(value).encode(), hashlib.sha256).hexdigest()[:24]


def mask(record: dict[str, Any], contract: Contract, role: str) -> dict[str, Any]:
    if role not in ACCESS:
        raise ValueError(f"unknown role {role!r}; one of {sorted(ACCESS)}")
    allowed = ACCESS[role]
    out = dict(record)
    for name, level in contract.pii.items():
        if name not in out or level in allowed or out[name] is None:
            continue
        out[name] = pseudonymize(out[name]) if level == "direct" else None
    return out
