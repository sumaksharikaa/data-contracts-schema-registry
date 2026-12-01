"""Command line.

python -m datacontracts lint                       # lint every contract
python -m datacontracts gate --base-ref origin/main  # the CI gate (exit 1 on any error)
python -m datacontracts gate --base-dir old/contracts --head-dir contracts
python -m datacontracts check proposals/payments.payment_initiated/v3.yaml
python -m datacontracts register --registry-url http://localhost:8081   # or the local registry
python -m datacontracts catalog                    # regenerate docs/CATALOG.md
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from datacontracts.catalog import render
from datacontracts.compat import check
from datacontracts.gate import checkout_base, gate
from datacontracts.model import Contract, lint, load_contracts
from datacontracts.registry import ConfluentRegistry, LocalRegistry

ROOT = Path(__file__).resolve().parents[2]


def registry(url: str | None, data: Path):
    return ConfluentRegistry(url) if url else LocalRegistry(data / "registry.json")


def main() -> None:
    p = argparse.ArgumentParser(
        prog="datacontracts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--contracts", default=str(ROOT / "contracts"))
    p.add_argument("--data", default=os.environ.get("CONTRACTS_DATA", "data"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("lint")
    g = sub.add_parser("gate")
    g.add_argument("--base-ref")
    g.add_argument("--base-dir")
    g.add_argument("--head-dir")
    c = sub.add_parser("check")
    c.add_argument("file")
    r = sub.add_parser("register")
    r.add_argument("--registry-url", default=os.environ.get("SCHEMA_REGISTRY_URL"))
    sub.add_parser("catalog")
    args = p.parse_args()
    contracts_dir = Path(args.contracts)

    if args.cmd == "lint":
        issues = [i for vs in load_contracts(contracts_dir).values() for c in vs for i in lint(c)]
        print("\n".join(issues) or "all contracts pass lint")
        sys.exit(1 if issues else 0)

    if args.cmd == "gate":
        head = Path(args.head_dir) if args.head_dir else contracts_dir
        base = Path(args.base_dir) if args.base_dir else checkout_base(args.base_ref or "HEAD~1", ROOT)
        findings = gate(base, head)
        for f in findings:
            print(f.annotation())
        errors = [f for f in findings if f.level == "error"]
        print(f"contract gate: {len(errors)} error(s), {len(findings) - len(errors)} warning(s)")
        sys.exit(1 if errors else 0)

    if args.cmd == "check":
        proposed = Contract.from_file(Path(args.file))
        existing = load_contracts(contracts_dir).get(proposed.subject, [])
        prior = [c.schema for c in existing if c.version < proposed.version]
        problems = lint(proposed) + [str(x) for x in check(proposed.schema, prior, proposed.compatibility)]
        print("\n".join(problems) or f"{proposed.subject} v{proposed.version} is compatible")
        sys.exit(1 if problems else 0)

    if args.cmd == "register":
        reg = registry(args.registry_url, Path(args.data))
        for subject, versions in load_contracts(contracts_dir).items():
            reg.set_compatibility(subject, versions[-1].compatibility)
            for v in versions:
                print(f"{subject} v{v.version} -> schema id {reg.register(subject, v.schema)}")
        return

    if args.cmd == "catalog":
        out = ROOT / "docs" / "CATALOG.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render(load_contracts(contracts_dir)))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
