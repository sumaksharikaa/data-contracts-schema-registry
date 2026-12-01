PY ?= python

.PHONY: install lint fmt test e2e gate catalog up down parity e2e-confluent clean

install:        ## Package + dev tools
	$(PY) -m pip install -e ".[dev,kafka]"

lint:           ## Code and contracts
	ruff check . && ruff format --check . && $(PY) -m datacontracts lint

fmt:
	ruff check --fix . && ruff format .

test:
	$(PY) -m pytest -q

e2e:            ## Full scenario with the local registry and file topics
	$(PY) scripts/run_e2e.py

gate:           ## What CI runs on a pull request: make gate BASE=origin/main
	$(PY) -m datacontracts gate --base-ref $(or $(BASE),origin/main)

catalog:        ## Regenerate docs/CATALOG.md
	$(PY) -m datacontracts catalog

up:             ## Kafka + Confluent Schema Registry
	docker compose up -d --wait

down:
	docker compose down -v

parity:         ## Local checker vs Confluent Schema Registry, case by case
	SCHEMA_REGISTRY_URL=http://localhost:8081 $(PY) scripts/registry_parity.py

e2e-confluent:  ## Full scenario on Kafka + Confluent Schema Registry
	SCHEMA_REGISTRY_URL=http://localhost:8081 KAFKA_BOOTSTRAP_SERVERS=localhost:9092 $(PY) scripts/run_e2e.py

clean:
	rm -rf data .pytest_cache
