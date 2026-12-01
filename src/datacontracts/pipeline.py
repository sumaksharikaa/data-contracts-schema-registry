"""Contract-enforcing producer and consumer.

The producer registers its contract's schema, validates every record against schema + quality
rules, and only then publishes it in Confluent wire format. Records that break the contract are
quarantined with reasons at the source and never reach consumers.

The consumer reads each message with the schema it was written with and resolves it to the
schema of the contract version the consumer was built against, then applies PII masking for its
role. A consumer on v1 and a consumer on v2 read the same topic side by side.

Topics are either files (local runs) or Kafka (CI and docker compose).
"""

from __future__ import annotations

import base64
import json
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from datacontracts import serde
from datacontracts.model import Contract
from datacontracts.privacy import mask
from datacontracts.quality import violations
from datacontracts.registry import Registry


# ------------------------------------------------------------------ topics
class FileTopic:
    """Append-only message log per topic; offsets are line numbers."""

    def __init__(self, root: Path, topic: str):
        self.path = root / f"{topic}.log"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, key: str | None, value: bytes, timestamp: datetime) -> None:
        with open(self.path, "a") as fh:
            fh.write(
                json.dumps({"key": key, "value": base64.b64encode(value).decode(), "ts": timestamp.isoformat()}) + "\n"
            )

    def flush(self) -> None:
        pass

    def read(self) -> Iterator[tuple[str | None, bytes, datetime]]:
        if not self.path.exists():
            return
        with open(self.path) as fh:
            for line in fh:
                m = json.loads(line)
                yield m["key"], base64.b64decode(m["value"]), datetime.fromisoformat(m["ts"])


class KafkaTopic:
    def __init__(self, bootstrap: str, topic: str):
        from confluent_kafka import Producer

        self.bootstrap, self.topic = bootstrap, topic
        self.producer = Producer({"bootstrap.servers": bootstrap, "enable.idempotence": True, "acks": "all"})

    def write(self, key: str | None, value: bytes, timestamp: datetime) -> None:
        self.producer.produce(self.topic, key=key, value=value, timestamp=int(timestamp.timestamp() * 1000))
        self.producer.poll(0)

    def flush(self) -> None:
        if self.producer.flush(30):
            raise RuntimeError("messages left undelivered")

    def read(self) -> Iterator[tuple[str | None, bytes, datetime]]:
        from confluent_kafka import Consumer

        c = Consumer(
            {
                "bootstrap.servers": self.bootstrap,
                "group.id": f"reader-{datetime.now().timestamp()}",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        c.subscribe([self.topic])
        idle = 0
        try:
            while idle < 5:
                msg = c.poll(1.0)
                if msg is None:
                    idle += 1
                    continue
                if msg.error():
                    raise RuntimeError(msg.error())
                idle = 0
                ts = datetime.fromtimestamp(msg.timestamp()[1] / 1000, tz=UTC)
                yield (msg.key().decode() if msg.key() else None), msg.value(), ts
        finally:
            c.close()


# ------------------------------------------------------------------ producer
class ContractProducer:
    def __init__(self, registry: Registry, contract: Contract, topic: FileTopic | KafkaTopic, quarantine: Path):
        self.contract = contract
        self.topic = topic
        self.quarantine = quarantine
        registry.set_compatibility(contract.subject, contract.compatibility)
        self.schema_id = registry.register(contract.subject, contract.schema)
        self.stats: Counter = Counter()

    def send(self, record: dict[str, Any], key: str | None = None) -> bool:
        problems = violations(record, self.contract)
        if problems:
            self._quarantine(record, problems)
            self.stats["quarantined"] += 1
            return False
        self.topic.write(key, serde.encode(self.schema_id, self.contract.schema, record), datetime.now(UTC))
        self.stats["published"] += 1
        return True

    def _quarantine(self, record: dict[str, Any], problems: list[str]) -> None:
        self.quarantine.parent.mkdir(parents=True, exist_ok=True)
        with open(self.quarantine, "a") as fh:
            fh.write(
                json.dumps(
                    {
                        "subject": self.contract.subject,
                        "contract_version": self.contract.version,
                        "reasons": problems,
                        "record": record,
                        "quarantined_at": datetime.now(UTC).isoformat(),
                    },
                    default=str,
                )
                + "\n"
            )

    def flush(self) -> None:
        self.topic.flush()


# ------------------------------------------------------------------ consumer
class ContractConsumer:
    def __init__(self, registry: Registry, reader: Contract, topic: FileTopic | KafkaTopic, role: str = "pii"):
        self.registry, self.reader, self.topic, self.role = registry, reader, topic, role
        self.by_writer_schema: Counter = Counter()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        for _, value, _ in self.topic.read():
            writer_id = serde.schema_id_of(value)
            self.by_writer_schema[writer_id] += 1
            record = serde.decode(value, self.registry.schema_by_id(writer_id), self.reader.schema)
            yield mask(record, self.reader, self.role)
