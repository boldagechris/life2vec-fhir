# life2vec-fhir

An open-source research prototype that integrates [life2vec-light](https://github.com/carlomarxdk/life2vec-light) with the [HL7 AI Transparency on FHIR IG 1.0.0](https://hl7.org/fhir/uv/aitransparency/1.0.0/en/index.html). The prototype asks whether a population foundation model trained on longitudinal registry-style data can be made observable, traceable and interoperable through machine-readable AI provenance.

> **Synthetic data only.** This project never uses real registry data, CPR numbers, patient records or the restricted life2vec weights. Models trained here **do not** reproduce the performance or knowledge of the published Danish life2vec model.

## Status
Phases 0–6 are complete, and Phase 7 (Synthea clinical data, steps 1–3) is implemented: investigation, model execution, transparency (manifests, FHIR, validation), persistence (HAPI FHIR + PostgreSQL), the exploratory hypothesis engine, the REST API with its research interface, and the scientific evaluation. `make demo` runs the whole workflow in about a minute, `make api` serves the interface at http://127.0.0.1:8000/ui/, and `make evaluation` reproduces the Phase 6 results ([`docs/evaluation.md`](docs/evaluation.md)). See [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md).

**What the results mean.**
* The findings are about provenance and standards: whether AI outputs can be traced, validated, stored, found and reproduced with HL7 AI Transparency on FHIR, and where the standard falls short (`docs/evaluation.md`, `docs/fhir-gap-analysis.md`).
* The model metrics (accuracy, AUC) are pipeline checks on simulated data. They say nothing about life2vec or about real people.

## Quick start
Requires `uv`, git and Docker (for the HL7 validator).

```sh
make demo       # everything below, from a clean state (needs Docker)
make setup      # submodule, Python 3.11.7 env, verified FHIR packages, healthcheck, .env
make data       # synthetic population (N=1000, SEED=42) + data-generation manifest
make train      # CPU training of a small life2vec-light model (~15 s) + training manifest
make evaluate   # held-out MLM/SOP metrics vs a unigram baseline + evaluation manifest
make infer      # person embeddings + inference manifest
make hypotheses # exploratory hypotheses + evidence + analysis manifest
make export     # FHIR collection/transaction bundles + provenance graph -> var/fhir/<run>/
make validate   # L1 official HL7 validator (IG 1.0.0) + L1 gate + L2 application rules
make up         # HAPI FHIR 9.0.0 + PostgreSQL on 127.0.0.1:8090, seeds THO terminology
make publish    # transaction to HAPI (refused unless the bundle passed validation)
make fetch      # read back from HAPI and re-check L2
make api        # REST API + research UI on http://127.0.0.1:8000 (docs at /docs, UI at /ui/)
make demo-synthea # Phase 7: the same workflow on Synthea clinical data, patient-level outputs (validation takes ~15 min)
make evaluation # Phase 6: provenance completeness, interoperability, G-12 experiment, reproducibility (two replicates)
make examples   # refresh the committed example bundles and results from the latest demo
make test       # full test suite (validator tests need Docker; HAPI tests need `make up`)
```

## Documentation
- [Upstream analysis](docs/upstream-analysis.md)
- [Architecture](docs/architecture.md)
- [FHIR mapping](docs/fhir-mapping.md)
- [Implementation plan](docs/implementation-plan.md)
- [FHIR gap analysis](docs/fhir-gap-analysis.md) (G-01 to G-28, with Phase 6 verdicts)
- [Clinical data from Synthea](docs/synthea.md) (Phase 7: patient-level outputs, input-to-output discovery)
- [Feedback to HL7](docs/hl7-feedback.md) (PR and Jira drafts: G-14, G-24, G-29, G-32)
- [Related work and positioning](docs/related-work.md) (first pass, not a systematic review)
- [Scientific evaluation](docs/evaluation.md) (completeness, reproducibility, interoperability, governance, answers to RQ1–RQ5)
- [Hypothesis engine and demo results](docs/hypothesis-engine.md)
- [Security assumptions and Statistics Denmark deployment requirements](docs/security.md)
- [Experimental profiles](docs/experimental-profiles.md) (enforcing the IG's mandatory AIAST label; **not** HL7)

## Authors
1. Christopher H. Gyldenkærne
2. Claude (Anthropic): Claude Opus 5.5 via Claude Code wrote most of the code, the evaluation and the documentation, under the first author's direction and review.

How to cite: see [`CITATION.cff`](CITATION.cff).

## Attribution
life2vec and life2vec-light are © Germans Savcisens et al., under the MIT licence. Cite Savcisens et al., *Using sequences of life-events to predict human lives*, Nature Computational Science 4, 43–56 (2024), doi:10.1038/s43588-023-00573-5. The AI Transparency IG is © HL7 International, CC0-1.0.
