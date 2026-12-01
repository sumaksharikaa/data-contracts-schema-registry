"""The contract gate: runs in CI on every pull request and blocks unsafe contract changes.

Compares the contracts directory on the branch with the base branch:
  - published versions are immutable: editing or deleting one is an error
  - versions are numbered 1, 2, 3 ... with no gaps
  - a new version must be compatible with earlier ones under the subject's mode
  - changing a subject's compatibility mode needs the new mode to hold for every version
  - every contract must pass lint (owner, consumers, PII classification, quality rules, SLA)

Output is GitHub Actions annotations, so problems show on the pull request's diff.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from datacontracts.compat import check
from datacontracts.model import Contract, lint, load_contracts


@dataclass
class Finding:
    level: str  # error | warning
    file: str
    message: str

    def annotation(self) -> str:
        return f"::{self.level} file={self.file}::{self.message}"


def _same(a: Contract, b: Contract) -> bool:
    return yaml.safe_load(a.path.read_text()) == yaml.safe_load(b.path.read_text())


def gate(base: Path, head: Path) -> list[Finding]:
    old, new = load_contracts(base), load_contracts(head)
    out: list[Finding] = []

    for subject, versions in old.items():
        head_versions = {c.version: c for c in new.get(subject, [])}
        for c in versions:
            rel = f"contracts/{subject}/v{c.version}.yaml"
            if c.version not in head_versions:
                out.append(
                    Finding(
                        "error",
                        rel,
                        f"published version v{c.version} of {subject} was deleted; "
                        "deprecate it instead (status: deprecated)",
                    )
                )
            elif not _same(c, head_versions[c.version]) and not _only_status_changed(c, head_versions[c.version]):
                out.append(
                    Finding(
                        "error",
                        rel,
                        f"published version v{c.version} of {subject} was modified; "
                        "contracts are immutable once published, add a new version",
                    )
                )

    for subject, versions in new.items():
        for c in versions:
            rel = f"contracts/{subject}/v{c.version}.yaml"
            out += [Finding("error", rel, msg) for msg in lint(c)]
        numbers = [c.version for c in versions]
        if numbers != list(range(1, len(numbers) + 1)):
            out.append(Finding("error", f"contracts/{subject}", f"versions must be 1..N without gaps, got {numbers}"))
            continue
        known = {c.version for c in old.get(subject, [])}
        for i, c in enumerate(versions):
            if c.version in known:
                continue
            rel = f"contracts/{subject}/v{c.version}.yaml"
            for p in check(c.schema, [v.schema for v in versions[:i]], c.compatibility):
                out.append(Finding("error", rel, f"breaks {c.compatibility} compatibility: {p}"))
            if i and c.compatibility != versions[i - 1].compatibility:
                all_prev = [v.schema for v in versions[:i]]
                for p in check(c.schema, all_prev, c.compatibility.replace("_TRANSITIVE", "") + "_TRANSITIVE"):
                    out.append(
                        Finding(
                            "error",
                            rel,
                            f"mode changed to {c.compatibility}, which earlier versions don't satisfy: {p}",
                        )
                    )
            removed = set(versions[i - 1].consumers) - set(c.consumers) if i else set()
            if removed:
                out.append(
                    Finding(
                        "warning",
                        rel,
                        f"consumers removed from the contract: {sorted(removed)}; "
                        "confirm they no longer read this subject",
                    )
                )
    return out


def _only_status_changed(a: Contract, b: Contract) -> bool:
    """Deprecating a published version is allowed; nothing else may change."""
    ra, rb = yaml.safe_load(a.path.read_text()), yaml.safe_load(b.path.read_text())
    ra.pop("status", None)
    rb.pop("status", None)
    return ra == rb


def checkout_base(ref: str, repo: Path, contracts_dir: str = "contracts") -> Path:
    """Materialize the base branch's contracts directory into a temp dir (empty if none)."""
    tmp = Path(tempfile.mkdtemp(prefix="contracts-base-"))
    try:
        names = subprocess.run(
            ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", ref, contracts_dir],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split()
    except subprocess.CalledProcessError:
        return tmp  # no such ref (first push): nothing published yet
    for name in names:
        content = subprocess.run(
            ["git", "-C", str(repo), "show", f"{ref}:{name}"], check=True, capture_output=True, text=True
        ).stdout
        dest = tmp / Path(name).relative_to(contracts_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
    return tmp
