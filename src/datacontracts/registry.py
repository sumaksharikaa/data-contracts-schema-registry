"""Schema registries behind one interface.

LocalRegistry is a file-backed registry with Confluent Schema Registry semantics: global schema
ids, versions per subject, a compatibility mode per subject, registration refused when the new
schema breaks the mode, and the same schema registering to the same id.

ConfluentRegistry talks to a real Confluent Schema Registry over its REST API. CI runs both
side by side and checks they agree.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

from fastavro.schema import parse_schema

from datacontracts.compat import Incompatibility, check


class IncompatibleSchemaError(Exception):
    def __init__(self, subject: str, problems: list[Incompatibility]):
        self.subject = subject
        self.problems = problems
        super().__init__(f"{subject}: " + "; ".join(str(p) for p in problems))


class Registry(Protocol):
    def set_compatibility(self, subject: str, mode: str) -> None: ...
    def register(self, subject: str, schema: dict[str, Any]) -> int: ...
    def schema_by_id(self, schema_id: int) -> dict[str, Any]: ...
    def versions(self, subject: str) -> list[dict[str, Any]]: ...
    def is_compatible(self, subject: str, schema: dict[str, Any]) -> tuple[bool, list[str]]: ...


def canonical(schema: dict[str, Any]) -> str:
    """Identity of a schema for id reuse. Avro's Parsing Canonical Form is NOT enough: it drops
    defaults, aliases and docs, and defaults decide compatibility. Two schemas that differ only
    in a default must get different ids."""
    parse_schema(json.loads(json.dumps(schema)), _write_hint=False)  # validate
    return json.dumps(schema, sort_keys=True, separators=(",", ":"))


class LocalRegistry:
    def __init__(self, path: Path):
        self.path = path
        self.state: dict[str, Any] = (
            json.loads(path.read_text()) if path.exists() else {"next_id": 1, "schemas": {}, "subjects": {}}
        )

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.path)

    def _subject(self, subject: str) -> dict[str, Any]:
        return self.state["subjects"].setdefault(subject, {"compatibility": "BACKWARD", "versions": []})

    def set_compatibility(self, subject: str, mode: str) -> None:
        self._subject(subject)["compatibility"] = mode.upper()
        self._save()

    def versions(self, subject: str) -> list[dict[str, Any]]:
        sub = self.state["subjects"].get(subject, {"versions": []})
        return [
            {"version": i + 1, "id": sid, "schema": self.state["schemas"][str(sid)]["schema"]}
            for i, sid in enumerate(sub["versions"])
        ]

    def schema_by_id(self, schema_id: int) -> dict[str, Any]:
        return self.state["schemas"][str(schema_id)]["schema"]

    def _id_for(self, schema: dict[str, Any]) -> int | None:
        form = canonical(schema)
        return next((int(i) for i, s in self.state["schemas"].items() if s["canonical"] == form), None)

    def is_compatible(self, subject: str, schema: dict[str, Any]) -> tuple[bool, list[str]]:
        sub = self._subject(subject)
        problems = check(schema, [v["schema"] for v in self.versions(subject)], sub["compatibility"])
        return not problems, [str(p) for p in problems]

    def register(self, subject: str, schema: dict[str, Any]) -> int:
        sub = self._subject(subject)
        existing = self._id_for(schema)
        if existing is not None and existing in sub["versions"]:
            return existing  # idempotent: same schema, same id
        problems = check(schema, [v["schema"] for v in self.versions(subject)], sub["compatibility"])
        if problems:
            raise IncompatibleSchemaError(subject, problems)
        if existing is None:
            existing = self.state["next_id"]
            self.state["next_id"] += 1
            self.state["schemas"][str(existing)] = {"schema": schema, "canonical": canonical(schema)}
        sub["versions"].append(existing)
        self._save()
        return existing


class ConfluentRegistry:
    """Minimal client for the Confluent Schema Registry REST API."""

    HEADERS = {"Content-Type": "application/vnd.schemaregistry.v1+json"}

    def __init__(self, url: str):
        import requests

        self.url = url.rstrip("/")
        self.http = requests.Session()
        self._cache: dict[int, dict[str, Any]] = {}

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None, ok=(200,)) -> Any:
        r = self.http.request(
            method, self.url + path, headers=self.HEADERS, data=json.dumps(body) if body else None, timeout=30
        )
        if r.status_code not in ok:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text}")
        return r.json()

    def set_compatibility(self, subject: str, mode: str) -> None:
        self._call("PUT", f"/config/{subject}", {"compatibility": mode.upper()})

    def register(self, subject: str, schema: dict[str, Any]) -> int:
        import requests

        r = self.http.post(
            f"{self.url}/subjects/{subject}/versions",
            headers=self.HEADERS,
            data=json.dumps({"schema": json.dumps(schema)}),
            timeout=30,
        )
        if r.status_code == 409:
            raise IncompatibleSchemaError(subject, [Incompatibility("", r.json().get("message", "incompatible"))])
        if r.status_code != 200:
            raise requests.HTTPError(f"register {subject} -> {r.status_code}: {r.text}")
        return r.json()["id"]

    def schema_by_id(self, schema_id: int) -> dict[str, Any]:
        if schema_id not in self._cache:
            self._cache[schema_id] = json.loads(self._call("GET", f"/schemas/ids/{schema_id}")["schema"])
        return self._cache[schema_id]

    def versions(self, subject: str) -> list[dict[str, Any]]:
        out = []
        for v in self._call("GET", f"/subjects/{subject}/versions", ok=(200, 404)) or []:
            if isinstance(v, int):
                d = self._call("GET", f"/subjects/{subject}/versions/{v}")
                out.append({"version": v, "id": d["id"], "schema": json.loads(d["schema"])})
        return out

    def is_compatible(self, subject: str, schema: dict[str, Any]) -> tuple[bool, list[str]]:
        r = self._call(
            "POST",
            f"/compatibility/subjects/{subject}/versions/latest?verbose=true",
            {"schema": json.dumps(schema)},
            ok=(200, 404),
        )
        if "is_compatible" not in r:  # 404: subject has no versions yet
            return True, []
        return bool(r["is_compatible"]), list(r.get("messages", []))
