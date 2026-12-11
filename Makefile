.PHONY: setup data train evaluate infer hypotheses demo ui api test test-fast clean manifests export validate up down publish fetch evaluation examples

DATASET ?= var/datasets/synthetic-registry-n1000-s42
CONFIG  ?= configs/demo.json
N       ?= 1000
SEED    ?= 42
# Most recently trained model unless given explicitly
MODEL   ?= $(shell ls -td var/models/*/ 2>/dev/null | head -1)

setup:
	git submodule update --init
	uv sync
	./scripts/fetch_fhir_packages.sh
	uv run python -m adapters.fhir.experimental_profiles
	docker run --rm -v "$(CURDIR)/infrastructure/hapi/healthcheck:/src" -w /src \
	  eclipse-temurin@sha256:a23dfdaf46f0fed2a5332565fe504fc02cfe0149ca68f6a58722ab96020cf68d javac --release 21 Health.java
	cd frontend && npm ci --no-audit --no-fund
	@[ -f .env ] || (printf 'POSTGRES_PASSWORD=%s\nL2VF_HAPI_PORT=8090\n' "$$(openssl rand -hex 24)" > .env && chmod 600 .env && echo "created .env")

data:
	uv run python -m data.synthetic --n-persons $(N) --seed $(SEED)

train:
	uv run python -m adapters.life2vec train --dataset $(DATASET) --config $(CONFIG)

evaluate:
	uv run python -m adapters.life2vec evaluate --dataset $(DATASET) --model $(MODEL)

infer:
	uv run python -m adapters.life2vec embed --dataset $(DATASET) --model $(MODEL)

hypotheses:
	uv run python -m hypotheses

# Full reproducible workflow from a clean state (needs Docker for validation and HAPI)
demo:
	rm -rf var/datasets var/work var/models var/outputs var/analyses var/manifests var/fhir
	$(MAKE) data
	$(MAKE) train
	$(MAKE) evaluate
	$(MAKE) infer
	$(MAKE) hypotheses
	$(MAKE) export
	$(MAKE) validate
	$(MAKE) up
	$(MAKE) publish
	$(MAKE) fetch
	@echo "Done. Browse the results with: make api  ->  http://127.0.0.1:8000/ui/"

test:
	uv run pytest -q

test-fast:
	uv run pytest -q -m "not slow"

clean:
	rm -rf var/work var/smoke

# --- Transparency layer (Phase 2) ---
RUN ?= $(shell ls -t var/manifests/*.json 2>/dev/null | xargs grep -l '"kind": "inference"' 2>/dev/null | head -1 | xargs -n1 basename 2>/dev/null | sed 's/.json//')

manifests:
	uv run python -m provenance list

export:
	uv run python -m provenance export $(if $(RUN),--inference-run $(RUN))

validate:
	uv run python -m provenance validate --bundle var/fhir/$(RUN)/bundle.json

# --- Persistence (Phase 3) ---
up:
	uv run python -m adapters.fhir.experimental_profiles
	docker compose up -d --wait --wait-timeout 600
	uv run python scripts/seed_hapi_terminology.py

down:
	docker compose down

publish:
	uv run python -m provenance publish --bundle var/fhir/$(RUN)/bundle.json

fetch:
	uv run python -m provenance fetch --bundle var/fhir/$(RUN)/bundle.json

# Refresh the committed example artefacts from the latest demo run
ANALYSIS ?= $(shell ls -td var/analyses/*/ 2>/dev/null | head -1)
examples:
	cp var/fhir/$(RUN)/bundle.json fhir/examples/demo-bundle.json
	cp var/fhir/$(RUN)/graph.json fhir/examples/demo-graph.json
	cp var/fhir/$(RUN)/transaction.json fhir/bundles/demo-transaction.json
	cp var/fhir/$(RUN)/server-bundle.json fhir/bundles/demo-server-export.json
	cp var/fhir/$(RUN)/validation-report.json fhir/validation/demo-validation-report.json
	cp $(ANALYSIS)hypotheses.json docs/results/demo-hypotheses.json
	cp $(ANALYSIS)evidence.json docs/results/demo-evidence.json

# --- Research interface (Phase 5) ---
ui:
	cd frontend && npm run build

# API + built UI on http://127.0.0.1:8000/ui/ (local only)
api: ui
	uv run uvicorn api.main:create_app --factory --host 127.0.0.1 --port 8000

# --- Scientific evaluation (Phase 6) ---
# Provenance completeness, interoperability (HL7 validator + HAPI) and reproducibility (two full
# replicates, a few minutes). Needs `make demo` first; compact results go to docs/results/.
evaluation:
	uv run python -m evaluation all --results docs/results
