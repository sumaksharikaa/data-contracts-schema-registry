from __future__ import annotations

import pytest

from compat_corpus import CASES, ID, rec
from datacontracts.compat import can_read, check


@pytest.mark.parametrize(("case", "old", "new", "mode", "expected"), CASES, ids=[c[0] for c in CASES])
def test_corpus(case, old, new, mode, expected):
    assert (not check(new, [old], mode)) is expected


def test_transitive_checks_every_earlier_version():
    v1 = rec(ID, {"name": "x", "type": "int"})
    v2 = rec(ID, {"name": "x", "type": "int"}, {"name": "y", "type": "int", "default": 0})
    v3 = rec(ID, {"name": "y", "type": "int", "default": 0})  # drops x, which v1 readers need (no default)
    assert check(v3, [v1, v2], "FORWARD") != []  # v2 readers need x too
    v2b = rec(ID, {"name": "x", "type": "int", "default": 0})
    assert check(v3, [v1, v2b], "FORWARD") == []  # only the latest (v2b) is checked
    assert check(v3, [v1, v2b], "FORWARD_TRANSITIVE") != []  # v1 still breaks


def test_named_type_references_resolve():
    old = rec(
        {"name": "a", "type": {"type": "enum", "name": "Color", "symbols": ["R", "G"]}},
        {"name": "b", "type": "com.example.Color"},
    )
    new = rec(
        {"name": "a", "type": {"type": "enum", "name": "Color", "symbols": ["R"]}}, {"name": "b", "type": "Color"}
    )
    problems = can_read(new, old)
    assert problems and all("missing writer symbols ['G']" in p.message for p in problems)
    assert len(problems) == 2  # both fields that use the type


def test_messages_point_at_the_field():
    problems = check(rec(ID, {"name": "x", "type": "int"}), [rec(ID)], "BACKWARD")
    assert str(problems[0]).endswith("/x: field is missing from the writer schema and the reader has no default")


def test_logical_types_compare_by_base_type():
    old = rec({"name": "t", "type": {"type": "long", "logicalType": "timestamp-millis"}})
    new = rec({"name": "t", "type": "long"})
    assert check(new, [old], "FULL") == []


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        check(rec(ID), [rec(ID)], "SIDEWAYS")
