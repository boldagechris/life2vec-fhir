.PHONY: setup data train evaluate infer test test-fast clean manifests export validate

DATASET ?= var/datasets/synthetic-registry-n1000-s42
CONFIG  ?= configs/demo.json
N       ?= 1000
SEED    ?= 42
# Most recently trained model unless given explicitly
MODEL   ?= $(shell ls -td var/models/*/ 2>/dev/null | head -1)

setup:
	git submodule update --init
	uv sync

data:
	uv run python -m data.synthetic --n-persons $(N) --seed $(SEED) --out var/datasets

train:
	uv run python -m adapters.life2vec train --dataset $(DATASET) --config $(CONFIG)

evaluate:
	uv run python -m adapters.life2vec evaluate --dataset $(DATASET) --model $(MODEL)

infer:
	uv run python -m adapters.life2vec embed --dataset $(DATASET) --model $(MODEL)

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
