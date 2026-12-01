"""Check the local compatibility checker against a real Confluent Schema Registry.

    SCHEMA_REGISTRY_URL=http://localhost:8081 python scripts/registry_parity.py

Every case in tests/compat_corpus.py is run through both: register the old schema under a fresh
subject with the case's mode, ask each registry whether the new schema is compatible, and
require the same answer (and that both match the expected verdict).
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from compat_corpus import CASES  # noqa: E402
from datacontracts.registry import ConfluentRegistry, LocalRegistry  # noqa: E402


def main() -> None:
    url = os.environ.get("SCHEMA_REGISTRY_URL", "http://localhost:8081")
    confluent = ConfluentRegistry(url)
    local = LocalRegistry(Path(tempfile.mkdtemp()) / "registry.json")
    run = uuid.uuid4().hex[:6]
    mismatches = 0
    print(f"{'case':48} {'mode':10} {'expected':9} {'local':6} {'confluent':9}")
    for i, (case, old, new, mode, expected) in enumerate(CASES):
        subject = f"parity-{run}-{i}"
        verdicts = []
        for reg in (local, confluent):
            reg.set_compatibility(subject, mode)
            reg.register(subject, old)
            ok, _ = reg.is_compatible(subject, new)
            verdicts.append(ok)
        agree = verdicts[0] == verdicts[1] == expected
        mismatches += not agree
        print(
            f"{case:48} {mode:10} {expected!s:9} {verdicts[0]!s:6} {verdicts[1]!s:9} {'' if agree else '<-- MISMATCH'}"
        )
    print(f"\n{len(CASES) - mismatches}/{len(CASES)} cases agree with Confluent Schema Registry")
    if mismatches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
