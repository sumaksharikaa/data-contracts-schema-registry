# Data contracts & schema governance

Data contracts for event streams, built so that a producer team can't silently break the teams
that consume their data. Each contract holds a versioned Avro schema plus ownership, consumers,
PII classification, quality rules and SLAs. They're enforced in three places:

1. **In CI.** A gate on every pull request blocks breaking schema changes, edits to published versions, and unclassified personal data.
2. **At the producer.** Records that break the schema or the quality rules are quarantined at the source, before they reach any consumer.
3. **At the consumer.** Every message carries its schema id, so consumers on different contract versions read the same topic safely. PII is masked by role.

[![CI](https://github.com/sumaksharikaa/data-contracts-schema-registry/actions/workflows/ci.yml/badge.svg)](https://github.com/sumaksharikaa/data-contracts-schema-registry/actions/workflows/ci.yml)

CI also runs everything against a real **Kafka + Confluent Schema Registry**, and checks the
compatibility checker gives the same verdict as Confluent on every test case.

## How it fits together

```mermaid
flowchart LR
    PR[pull request<br/>changes contracts/] --> G{contract gate<br/>in CI}
    G -->|breaking, edited,<br/>unclassified PII| X[blocked, with<br/>annotations on the diff]
    G -->|compatible| M[merge]
    M --> R[(schema registry<br/>subject · versions · mode)]
    P[producer] -->|validate schema<br/>+ quality rules| Q{ok?}
    Q -->|no| QU[(quarantine<br/>with reasons)]
    Q -->|yes| T[(topic<br/>magic byte · schema id · Avro)]
    R -.-> P
    T --> C1[consumer on v1]
    T --> C2[consumer on v2]
    R -.-> C1
    R -.-> C2
    C1 --> PM[PII masking by role]
    C2 --> PM
    T --> S[SLA check<br/>freshness · volume]
```

## A contract

```yaml
subject: payments.payment_initiated
version: 2
owner: {team: payments-platform, email: payments-platform@example.com}
compatibility: FULL_TRANSITIVE        # every consumer version can read every producer version
consumers: [fraud-scoring, finance-reconciliation, analytics-warehouse]
schema: { ...Avro record... }
pii: {}                               # customers.profile_updated classifies email, phone, city, state
quality:
  - {field: amount_cents, rule: range, min: 1, max: 100000000}
  - {field: payment_id, rule: regex, pattern: "^PAY-[0-9]{10}$"}
sla: {freshness_minutes: 15, min_daily_records: 500}
```

The full list is in [docs/CATALOG.md](docs/CATALOG.md), which is generated from the contracts.
CI fails if the catalog falls out of date.

## What it demonstrates

| Area | How |
| --- | --- |
| Schema evolution rules | An Avro compatibility checker built from the spec's resolution rules: type promotion, defaults, aliases, enum defaults, unions, named types, nested records. Supports `BACKWARD` / `FORWARD` / `FULL`, each optionally `_TRANSITIVE` |
| Parity with industry tooling | 25 evolution cases run through both this checker and Confluent Schema Registry in CI, which must agree on every one |
| Schema registry | File-backed registry with Confluent semantics: global ids, versions per subject, a mode per subject, refusal on break, idempotent re-registration. The same code runs against the real registry's REST API |
| CI gate | Published versions are immutable (only deprecation is allowed), versions have no gaps, new versions must satisfy the mode, and lint rules apply. Problems show as GitHub annotations on the PR |
| Enforcement at the source | Schema validation plus quality rules (regex, range, allowed values, not-null, max length). Failures are quarantined with reasons and never published |
| Wire format | Confluent framing (magic byte, 4-byte schema id, Avro binary), so any Confluent-compatible consumer can read it |
| Mixed-version consumers | A v1 consumer reads v2 data (new enum value → the enum default, new field ignored), and a v2 consumer reads v1 data (new field → its default) |
| Privacy | PII classes (`direct`, `quasi`, `sensitive`) drive masking per role. Direct identifiers become keyed HMAC hashes, which can still be joined and counted but not reversed |
| Lint | Owner, consumers, SLA, valid rules, and a check that any field that looks like personal data (`email`, `phone`, `ssn` …) is classified |
| SLAs | Freshness and daily volume per data product, checked against what actually landed |

## The scenario (`scripts/run_e2e.py`, and in CI)

```
producers
  [ok] every record either published or quarantined: 2000
  [ok] bad records stopped at the source: True
  published 966 (v1) + 969 (v2), quarantined 65
  [ok] registry refuses the breaking v3: True
consumers
  [ok] v1 consumer sees API payments as UNKNOWN (enum default): 0
  [ok] v2 consumer reads v1 data with the default: True
  [ok] nothing published breaks a quality rule: 0
privacy
  [ok] analytics role sees hashed emails: True
  [ok] hashes still join (same input, same hash): 285
SLAs
  [ok] customer profiles breach freshness (feed 3 days late): (False, True)
contract gate
  [ok] breaking v3 blocked with 3 distinct problems: True
    breaks FULL_TRANSITIVE compatibility: new data read by v1 schema/account_id: field is missing from the writer schema and the reader has no default
    breaks FULL_TRANSITIVE compatibility: new data read by v1 schema/fee_cents: reader type int cannot read writer type long
  [ok] editing a published version is blocked: True
  [ok] deprecating a published version is allowed: []
ALL EXPECTATIONS MET
```

The proposed v3 in [`proposals/`](proposals/payments.payment_initiated/v3.yaml) renames a field,
widens `int` to `long` and drops an enum symbol. Each change alone breaks some consumer, and the
gate names which consumer and why.

## Run it

You need Python 3.11+ (and Docker for the Confluent part).

```bash
make install
make test             # 43 tests: compatibility cases, registry, wire format, gate, masking, SLAs
make e2e              # full scenario with the local registry and file topics, under a second
python -m datacontracts check proposals/payments.payment_initiated/v3.yaml   # try a proposal

make up               # Kafka + Confluent Schema Registry
make parity           # checker vs Confluent, case by case
make e2e-confluent    # full scenario on Kafka + Confluent Schema Registry
```

## Design notes

- **Why FULL_TRANSITIVE for payments?** Fraud scoring, reconciliation and the warehouse upgrade on their own schedules, so any consumer version must read any producer version. Profiles use BACKWARD: consumers upgrade first, then the producer.
- **Why enum defaults matter.** Adding `API` to `channel` would break every v1 consumer, except that v1 declared `default: UNKNOWN`. Planning for evolution in v1 is what makes v2 safe.
- **Why validate at the producer?** Bad data is cheapest to stop before it's published. Once it's on a shared topic, every consumer pays for it. Quarantined records keep their reasons, so the owning team can fix and replay them.
- **Why immutable versions?** Consumers may have code generated from v1. Changing v1 in place would break them without any version change to warn them. Deprecation is the only edit allowed.
- **Hashing PII with a key.** A plain hash of an email can be reversed by hashing a list of known emails. The HMAC key (`PII_HASH_KEY`) lives with the platform, not with consumers.

## Layout

```
contracts/<subject>/v<N>.yaml   the contracts (one file per version)
proposals/                      a breaking change, kept for the demo and tests
docs/CATALOG.md                 generated catalog
src/datacontracts/
  compat.py      Avro compatibility rules and modes
  model.py       contract loading and lint
  registry.py    local registry + Confluent REST client
  gate.py        the CI gate
  serde.py       Confluent wire format
  quality.py     schema + rule validation
  privacy.py     PII masking by role
  pipeline.py    contract-enforcing producer and consumer, file and Kafka topics
  sla.py         freshness and volume
  catalog.py     catalog generator
scripts/run_e2e.py         the scenario
scripts/registry_parity.py checker vs Confluent Schema Registry
```

All data is synthetic.
