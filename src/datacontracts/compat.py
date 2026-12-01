"""Avro schema compatibility, following the Avro specification's schema-resolution rules
(the same rules Confluent Schema Registry enforces).

can_read(reader, writer) lists every reason data written with `writer` could NOT be read by a
consumer using `reader`. Compatibility modes are built from it:

  BACKWARD   the new schema can read data written with the previous one (upgrade consumers first)
  FORWARD    the previous schema can read data written with the new one (upgrade producers first)
  FULL       both
  *_TRANSITIVE  against every earlier version, not just the latest
  NONE       no check
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PRIMITIVES = {"null", "boolean", "int", "long", "float", "double", "bytes", "string"}
# writer type -> reader types that can read it (Avro "promotion")
PROMOTIONS = {
    "int": {"int", "long", "float", "double"},
    "long": {"long", "float", "double"},
    "float": {"float", "double"},
    "string": {"string", "bytes"},
    "bytes": {"bytes", "string"},
}
MODES = {"BACKWARD", "FORWARD", "FULL", "BACKWARD_TRANSITIVE", "FORWARD_TRANSITIVE", "FULL_TRANSITIVE", "NONE"}


@dataclass(frozen=True)
class Incompatibility:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '/'}: {self.message}"


class _Names:
    """Named types (record/enum/fixed) defined anywhere in a schema, by full name, so that
    references like "com.example.Currency" can be resolved."""

    def __init__(self, schema: Any):
        self.types: dict[str, dict[str, Any]] = {}
        self._collect(schema, None)

    def _collect(self, s: Any, ns: str | None) -> None:
        if isinstance(s, list):
            for b in s:
                self._collect(b, ns)
        elif isinstance(s, dict):
            t = s.get("type")
            if t in ("record", "enum", "fixed", "error"):
                full = full_name(s, ns)
                self.types[full] = s
                self.types.setdefault(s["name"], s)
                inner_ns = full.rsplit(".", 1)[0] if "." in full else None
                for f in s.get("fields", []):
                    self._collect(f["type"], inner_ns)
            elif t == "array":
                self._collect(s["items"], ns)
            elif t == "map":
                self._collect(s["values"], ns)
            elif isinstance(t, (dict, list)):
                self._collect(t, ns)

    def resolve(self, s: Any) -> Any:
        if isinstance(s, str) and s not in PRIMITIVES:
            if s not in self.types:
                raise ValueError(f"unknown named type {s!r}")
            return self.types[s]
        if isinstance(s, dict) and isinstance(s.get("type"), (dict, list)):
            return self.resolve(s["type"])
        if isinstance(s, dict) and isinstance(s.get("type"), str) and s["type"] in PRIMITIVES:
            return s["type"]  # {"type": "long", "logicalType": ...} reads like its base type
        if (
            isinstance(s, dict)
            and isinstance(s.get("type"), str)
            and s["type"] not in ("record", "enum", "fixed", "array", "map", "error")
        ):
            return self.resolve(s["type"])
        return s


def full_name(s: dict[str, Any], ns: str | None = None) -> str:
    name = s["name"]
    if "." in name:
        return name
    space = s.get("namespace", ns)
    return f"{space}.{name}" if space else name


def kind(s: Any) -> str:
    if isinstance(s, list):
        return "union"
    if isinstance(s, str):
        return s
    return "error" if s["type"] == "error" else s["type"]


def _name_matches(reader: dict[str, Any], writer: dict[str, Any]) -> bool:
    if reader["name"].split(".")[-1] == writer["name"].split(".")[-1]:
        return True
    writer_names = {writer["name"], full_name(writer)}
    return any(
        a in writer_names or a.split(".")[-1] == writer["name"].split(".")[-1] for a in reader.get("aliases", [])
    )


def can_read(reader: Any, writer: Any) -> list[Incompatibility]:
    rn, wn = _Names(reader), _Names(writer)
    return _check(reader, writer, rn, wn, "", set())


def _check(r: Any, w: Any, rn: _Names, wn: _Names, path: str, seen: set) -> list[Incompatibility]:
    r, w = rn.resolve(r), wn.resolve(w)
    rk, wk = kind(r), kind(w)

    if wk == "union":
        out = []
        for i, branch in enumerate(w):
            out += _check(r, branch, rn, wn, f"{path}[writer union {i}: {kind(wn.resolve(branch))}]", seen)
        return out
    if rk == "union":
        for branch in r:
            if not _check(branch, w, rn, wn, path, seen):
                return []
        return [
            Incompatibility(path, f"reader union {[kind(rn.resolve(b)) for b in r]} has no branch for writer type {wk}")
        ]

    if wk in PRIMITIVES or rk in PRIMITIVES:
        if wk in PRIMITIVES and rk in PROMOTIONS.get(wk, {wk}):
            return []
        return [Incompatibility(path, f"reader type {rk} cannot read writer type {wk}")]

    if rk != wk:
        return [Incompatibility(path, f"reader type {rk} cannot read writer type {wk}")]

    if rk == "array":
        return _check(r["items"], w["items"], rn, wn, f"{path}/items", seen)
    if rk == "map":
        return _check(r["values"], w["values"], rn, wn, f"{path}/values", seen)
    if rk == "fixed":
        out = []
        if not _name_matches(r, w):
            out.append(Incompatibility(path, f"fixed name {r['name']} != {w['name']}"))
        if r["size"] != w["size"]:
            out.append(Incompatibility(path, f"fixed size {r['size']} != {w['size']}"))
        return out
    if rk == "enum":
        if not _name_matches(r, w):
            return [Incompatibility(path, f"enum name {r['name']} != {w['name']}")]
        missing = [s for s in w["symbols"] if s not in r["symbols"]]
        if missing and "default" not in r:
            return [
                Incompatibility(path, f"reader enum {r['name']} is missing writer symbols {missing} and has no default")
            ]
        return []
    # record
    if not _name_matches(r, w):
        return [Incompatibility(path, f"record name {r['name']} != {w['name']}")]
    key = (id(r), id(w))
    if key in seen:  # recursive type: already being checked further up
        return []
    seen = seen | {key}
    out = []
    writer_fields = {f["name"]: f for f in w["fields"]}
    for rf in r["fields"]:
        wf = writer_fields.get(rf["name"]) or next(
            (writer_fields[a] for a in rf.get("aliases", []) if a in writer_fields), None
        )
        fpath = f"{path}/{rf['name']}"
        if wf is None:
            if "default" not in rf:
                out.append(
                    Incompatibility(fpath, "field is missing from the writer schema and the reader has no default")
                )
            continue
        out += _check(rf["type"], wf["type"], rn, wn, fpath, seen)
    return out


def check(new: Any, previous: list[Any], mode: str) -> list[Incompatibility]:
    """Check a proposed schema against earlier versions (oldest first) under a mode."""
    mode = mode.upper()
    if mode not in MODES:
        raise ValueError(f"unknown compatibility mode {mode}")
    if mode == "NONE" or not previous:
        return []
    against = previous if mode.endswith("_TRANSITIVE") else previous[-1:]
    base = mode.replace("_TRANSITIVE", "")
    out: list[Incompatibility] = []
    for i, old in enumerate(against):
        label = f"v{len(previous) - len(against) + i + 1}"
        if base in ("BACKWARD", "FULL"):
            out += [Incompatibility(f"{label} data read by new schema{x.path}", x.message) for x in can_read(new, old)]
        if base in ("FORWARD", "FULL"):
            out += [Incompatibility(f"new data read by {label} schema{x.path}", x.message) for x in can_read(old, new)]
    return out
