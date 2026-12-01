"""Confluent wire format: magic byte 0, 4-byte big-endian schema id, Avro binary body.

Every message carries the id of the schema it was written with, so a consumer can always find
the writer schema and resolve it against the reader schema it was built for.
"""

from __future__ import annotations

import io
import json
import struct
from typing import Any

import fastavro

MAGIC = 0


def _parsed(schema: dict[str, Any]) -> Any:
    return fastavro.parse_schema(json.loads(json.dumps(schema)), _write_hint=False)


def encode(schema_id: int, schema: dict[str, Any], record: dict[str, Any]) -> bytes:
    buf = io.BytesIO()
    buf.write(struct.pack(">bI", MAGIC, schema_id))
    fastavro.schemaless_writer(buf, _parsed(schema), record)
    return buf.getvalue()


def schema_id_of(message: bytes) -> int:
    magic, schema_id = struct.unpack(">bI", message[:5])
    if magic != MAGIC:
        raise ValueError(f"not Confluent wire format (magic byte {magic})")
    return schema_id


def decode(message: bytes, writer_schema: dict[str, Any], reader_schema: dict[str, Any] | None = None) -> dict:
    """Decode with the writer's schema, projected onto the reader's (Avro schema resolution)."""
    schema_id_of(message)
    return fastavro.schemaless_reader(
        io.BytesIO(message[5:]), _parsed(writer_schema), _parsed(reader_schema) if reader_schema else None
    )
