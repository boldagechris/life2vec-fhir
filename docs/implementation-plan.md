# Implementation plan

Each phase ends with its test suite run and `IMPLEMENTATION_STATUS.md` updated with the actual results.

## Phase 0: Technical investigation ✅ (this commit)
Deliverables: `upstream-analysis.md`, `architecture.md`, `fhir-mapping.md`, this plan, `upstream-pins.json`, `IMPLEMENTATION_STATUS.md`, and a seeded `fhir-gap-analysis.md`.

## Phase 1: Model execution

1. **Environment.** Python 3.11.7 through `uv`. `pyproject.toml` with exact pins, plus `uv.lock`. Add the life2vec-light submodule at `9a0ef7a`.
2. **Smoke test of the unmodified upstream.** Run the `simple_workflow` steps on upstream's own dummy data in an isolated workdir. This settles the U10 (dask-expr) and U6 questions before any adapter code is written.
3. **Synthetic generator** (`data/synthetic/generator.py`, `data/schemas/*.json`):
   * Config: `n_persons` (default 1000), seed, time window.
   * Event tables: demographics, residence, education, employment/unemployment spells, income band (yearly), healthcare encounters, diagnoses. The codes are synthetic placeholders (e.g. `DIAG_SYN_A`), not ICD-10. This avoids any appearance of real clinical coding.
   * **Planted relationships** with known parameters. Examples: unemployment spell → higher rate of synthetic diagnosis `DIAG_SYN_B` in the next 12 months (rate ratio parameter); education level → income band shift; one null variable with no relationship, used as a negative control.
   * Dataset manifest with every required field (spec §5) and SHA-256 over a canonical file listing.
4. **Semantic layer.** `TokenSource` subclasses for each table, with versioned token rules (`PREPROCESSING_VERSION`). Vocabulary from the train split only (the upstream behaviour). Person-level split (upstream `UserPopulation.data_split`). Temporal cutoff: model inputs use events before `threshold`, and outcome labels come from events after it.
5. **Model adapter** (`adapters/life2vec/`): `ingest()`, `prepare()`, `train()`, `load_checkpoint()`, `embed()`, `evaluate()`. Each returns a typed result plus a run record. Includes the scheduler fix (U3) and the embedding extraction (U5).
6. **CPU demo config.** Tiny hyperparameters with a target of under 5 minutes on a laptop.
7. **Tests.** Dataset reproducibility (same seed → identical SHA-256). Different seed → different hash. Adapter round-trip: train → save → load → embed. Inference repeatability (sets Deterministic vs Non-Deterministic AIKind). Person-level split disjointness. No post-threshold events in model input.

## Phase 2: Transparency

1. `provenance/manifest.py`: a pydantic model for the execution manifest (spec §7), written read-only, with a `kind` of `data-generation | preprocessing | training | evaluation | inference | analysis`. It captures the environment (python, platform, `uv pip freeze`, torch threads/device), git commit/dirty, submodule commit, and seeds.
2. `models/model_card.py`: generates the Markdown model card from the training manifest plus static text.
3. `adapters/fhir/`: builders per resource (`fhir.resources` R4 classes for structural typing, pinned to the R4B/R4 package variant that supports 4.0.1, to be verified). `bundle.py` builds transaction and collection bundles.
4. `fhir/validation/`: download the pinned validator jar and verify its SHA-256. Run it through a pinned Temurin container or a local JRE. Wrap it so the output is parsed into an `OperationOutcome` summary that keeps the raw output.
5. `provenance/checks.py`: L2 application rules.
6. **Tests.** Mapping unit tests. L1 validation of the generated bundle. Negative tests (spec §17): missing AIAST, missing model reference, unresolvable target, wrong profile URL, missing manifest field, invalid resource type, tampered dataset checksum. Each negative test asserts *which* layer (L1 or L2) detects it.

## Phase 3: Persistence

`docker-compose.yml` with PostgreSQL and HAPI JPA starter, both pinned by digest. Health checks, a named volume, and only `127.0.0.1` port bindings. The IG packages are installed through `hapi.fhir.implementationguides` with the pinned versions, and the request validation interceptor is enabled. Tests: transaction POST, read-back, `Provenance?target=` search, and HAPI rejecting a non-conformant resource. If HAPI's validation behaviour differs from the CLI validator, record it as a finding; don't hide it.

## Phase 4: Knowledge generation

`hypotheses/`: cosine similarity, k-means clustering (seeded, k chosen by silhouette and reported), cohort comparisons, associations (logistic regression / rate ratios with CIs), temporal patterns, and a baseline comparison (the same probe on bag-of-tokens counts vs. embeddings). Benjamini–Hochberg correction across the tested family. The **planted relationships** from Phase 1 act as ground truth: report recovery honestly, including failures. There are no LLM calls. Hypothesis text comes from templates filled with computed values.

## Phase 5: API and research interface

FastAPI endpoints (spec §11) with pydantic schemas. Background jobs use a local thread/process pool with state in SQLite. HAPI is proxied only for read-through of FHIR JSON. React + TypeScript (Vite) views: models, datasets, runs, hypotheses, provenance graph (a graph library pinned exactly, e.g. Cytoscape.js), and the FHIR inspector showing L1/L2 validation results.

## Phase 6: Scientific evaluation

Metrics:
* provenance completeness: the share of spec §7 fields reachable from the output through FHIR vs. through the manifest
* reproducibility: rerun with the same seed and compare hashes
* interoperability: validator pass and HAPI round-trip fidelity
* semantic adequacy: per gap, in `fhir-gap-analysis.md`

Final deliverables are the completed gap analysis and `docs/security.md`, which covers the Statistics Denmark deployment requirements.

## Open technical questions

| # | Question | Resolve in |
|---|---|---|
| Q1 | Does the life2vec-light pipeline run under its pinned deps on macOS arm64 / Python 3.11 (dask-expr, performer-pytorch with torch 2.3)? | Phase 1 step 2 |
| Q2 | Is inference bit-for-bit repeatable on CPU given the Performer random features fixed in the checkpoint? | Phase 1 tests |
| Q3 | Which Python FHIR model library correctly targets R4 4.0.1? (`fhir.resources` ≥7 defaults to R5.) Do we need one at all, or is a plain dict + validator better? | Phase 2 |
| Q4 | Does the HL7 validator resolve the `AIagent` profile discriminator inside a collection Bundle without the Device declaring `meta.profile`? | Phase 2 |
| Q5 | Does HAPI 9.x load `hl7.fhir.uv.aitransparency#1.0.0` and its dependencies offline, and does it enforce `ai-target-aiast`? | **Resolved (Phase 3).** It loads offline from local `file://` packages. `ai-target-aiast` is **not** enforced (warning severity). AIAST needs extra terminology setup (G-19). |
| Q6 | Is HTEST appropriate for synthetic **non-health** data, or should only `meta.tag` be used there? | **Resolved (Phase 6).** HTEST is the only test-data code in v3-ActReason, and its definition covers synthetic *health* data. It is kept on every resource, with the narrative stating that the data is synthetic. The partial fit is recorded in G-02. |
| Q7 | Should training Provenance use AI-Provenance? (Current decision: no, see fhir-mapping §5.) | **Resolved (Phase 6): no.** `ai-target-aiast` would force an AIAST label onto the model Device, and the IG's scope is AI-asserted data (G-03, AD-5). |
