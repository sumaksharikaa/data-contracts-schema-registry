"""Schema-evolution cases with known verdicts. The unit tests check the local checker against
`expected`; scripts/registry_parity.py checks Confluent Schema Registry gives the same answers."""

from __future__ import annotations

from typing import Any


def rec(*fields: dict[str, Any], name: str = "Event") -> dict[str, Any]:
    return {"type": "record", "name": name, "namespace": "com.example", "fields": list(fields)}


ID = {"name": "id", "type": "string"}
CASES: list[tuple[str, dict, dict, str, bool]] = [
    # (case, old schema, new schema, mode, compatible?)
    ("add field with default", rec(ID), rec(ID, {"name": "x", "type": "int", "default": 0}), "BACKWARD", True),
    ("add field without default", rec(ID), rec(ID, {"name": "x", "type": "int"}), "BACKWARD", False),
    ("add field without default, forward", rec(ID), rec(ID, {"name": "x", "type": "int"}), "FORWARD", True),
    ("remove field without default", rec(ID, {"name": "x", "type": "int"}), rec(ID), "FORWARD", False),
    ("remove field without default, backward", rec(ID, {"name": "x", "type": "int"}), rec(ID), "BACKWARD", True),
    ("remove field with default", rec(ID, {"name": "x", "type": "int", "default": 1}), rec(ID), "FULL", True),
    ("widen int to long", rec({"name": "n", "type": "int"}), rec({"name": "n", "type": "long"}), "BACKWARD", True),
    (
        "widen int to long, forward",
        rec({"name": "n", "type": "int"}),
        rec({"name": "n", "type": "long"}),
        "FORWARD",
        False,
    ),
    (
        "narrow double to float",
        rec({"name": "n", "type": "double"}),
        rec({"name": "n", "type": "float"}),
        "BACKWARD",
        False,
    ),
    ("string to bytes", rec({"name": "s", "type": "string"}), rec({"name": "s", "type": "bytes"}), "BACKWARD", True),
    (
        "add enum symbol",
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B"]}}),
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B", "C"]}}),
        "BACKWARD",
        True,
    ),
    (
        "add enum symbol, forward, no default",
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B"]}}),
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B", "C"]}}),
        "FORWARD",
        False,
    ),
    (
        "add enum symbol, forward, reader default",
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B"], "default": "A"}}),
        rec({"name": "e", "type": {"type": "enum", "name": "E", "symbols": ["A", "B", "C"], "default": "A"}}),
        "FORWARD",
        True,
    ),
    (
        "make field nullable",
        rec({"name": "s", "type": "string"}),
        rec({"name": "s", "type": ["null", "string"]}),
        "BACKWARD",
        True,
    ),
    (
        "make field nullable, forward",
        rec({"name": "s", "type": "string"}),
        rec({"name": "s", "type": ["null", "string"]}),
        "FORWARD",
        False,
    ),
    (
        "add union branch",
        rec({"name": "u", "type": ["null", "string"]}),
        rec({"name": "u", "type": ["null", "string", "int"]}),
        "BACKWARD",
        True,
    ),
    (
        "add union branch, forward",
        rec({"name": "u", "type": ["null", "string"]}),
        rec({"name": "u", "type": ["null", "string", "int"]}),
        "FORWARD",
        False,
    ),
    (
        "rename field with alias",
        rec({"name": "old", "type": "string"}),
        rec({"name": "new", "type": "string", "aliases": ["old"]}),
        "BACKWARD",
        True,
    ),
    (
        "rename field without alias",
        rec({"name": "old", "type": "string"}),
        rec({"name": "new", "type": "string"}),
        "BACKWARD",
        False,
    ),
    ("rename record", rec(ID, name="A"), rec(ID, name="B"), "BACKWARD", False),
    (
        "array items int to long",
        rec({"name": "a", "type": {"type": "array", "items": "int"}}),
        rec({"name": "a", "type": {"type": "array", "items": "long"}}),
        "BACKWARD",
        True,
    ),
    (
        "map values string to int",
        rec({"name": "m", "type": {"type": "map", "values": "string"}}),
        rec({"name": "m", "type": {"type": "map", "values": "int"}}),
        "BACKWARD",
        False,
    ),
    (
        "fixed size change",
        rec({"name": "f", "type": {"type": "fixed", "name": "F", "size": 8}}),
        rec({"name": "f", "type": {"type": "fixed", "name": "F", "size": 16}}),
        "BACKWARD",
        False,
    ),
    (
        "nested record gains defaulted field",
        rec({"name": "addr", "type": rec({"name": "zip", "type": "string"}, name="Address")}),
        rec(
            {
                "name": "addr",
                "type": rec(
                    {"name": "zip", "type": "string"},
                    {"name": "unit", "type": ["null", "string"], "default": None},
                    name="Address",
                ),
            }
        ),
        "FULL",
        True,
    ),
    (
        "change field type entirely",
        rec({"name": "x", "type": "string"}),
        rec({"name": "x", "type": "int"}),
        "FULL",
        False,
    ),
]
