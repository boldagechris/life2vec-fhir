# Implementation status

Last updated: 2026-12-11 (Phase 7, steps 1–3)

## Completed work
- **Phase 0: Technical investigation**
  - Inspected life2vec-light @ `9a0ef7a`, life2vec @ `5601191`, aitransparency-ig @ tag `1.0.0` (`f6aa9d9`).
  - Inspected the published package `hl7.fhir.uv.aitransparency#1.0.0` and its dependencies `security-label-ds4p#1.0.0`, `hl7.terminology.r4#7.5.0` and `hl7.fhir.uv.extensions.r4#5.4.1`.
  - Wrote `docs/upstream-analysis.md`, `docs/architecture.md`, `docs/fhir-mapping.md` and `docs/implementation-plan.md`, plus a seeded `docs/fhir-gap-analysis.md`.
  - Recorded pins in `upstream-pins.json`.
- **Phase 1: Model execution**
  - Environment: Python 3.11.7 via `uv`. `pyproject.toml` pins the direct dependencies and `uv.lock` pins the transitive ones. life2vec-light is a git submodule at `9a0ef7a`, unmodified.
  - `scripts/upstream_smoke.py`: the unmodified upstream `simple_workflow` runs on upstream dummy data (with the U10 and U13 workarounds).
  - `data/synthetic/`: deterministic generator (default 1,000 persons, configurable). It writes 6 tables (demographics, residence, education, labour, income band, health encounters and diagnoses) plus a manifest with every spec §5 field. There are 5 planted relationships and 1 negative control. Schema: `data/schemas/synthetic_registry_v1.json`.
  - `adapters/life2vec/`:
    - Generic `EventSource` token sources and person-level split.
    - Temporal cutoff at 2026-01-01, enforced by upstream.
    - Training (MLM + SOP), a checkpoint guarded by SHA-256, evaluation against a unigram baseline, and CLS / mean-pooled person embeddings.
    - Each operation returns an `ExecutionManifest` (see Phase 2). This replaced the interim `RunRecord`.
  - `provenance/environment.py`: captures code version, dependencies and execution environment.
  - `Makefile` targets: `setup data train evaluate infer test test-fast clean`.
- **Phase 2: Transparency**
  - `provenance/manifest.py`: pydantic `ExecutionManifest` covering every spec §7 field, with kinds `data-generation | preprocessing | training | evaluation | inference | analysis`.
    - The store is write-once: `O_EXCL`, files are mode 0444, and an overwrite raises.
    - A preprocessing run id is created once per workdir cache and reused while that cache serves later calls (until Phase 6 it was content-derived; G-26). A recomputation must reproduce the same outputs.
    - Each manifest carries an integrity note that hashes are not proof of authenticity.
    - Manifests store repo-relative paths, so no home directories leak into shared records.
  - `models/model_card.py`: Markdown model card built only from manifests. It covers intended and inappropriate use, training data, architecture, evaluation, limitations, bias, ownership and version.
  - `adapters/fhir/`: terminology constants copied from the pinned packages, resource builders, collection and transaction bundles. Plain dicts are used, and the HL7 validator is the conformance authority (Q3 resolved).
  - `provenance/lineage.py`: resolves inference → checkpoint → training → preprocessing → dataset → data generation through manifest fields and builds the 18 resources described in `docs/fhir-mapping.md` §9.
  - `provenance/graph.py`: JSON provenance graph. Each edge is labelled with its origin (`fhir` or `manifest`), and `trace_back()` walks from an output to its sources.
  - `provenance/checks.py`: L2 application rules L2-TYPE, L2-REF, L2-PROFILE, L2-SYNTHETIC, L2-AIAST-TARGET, L2-AIAST-COVERED, L2-AI-AGENT, L2-TRAINING, L2-MANIFEST and L2-TRACE.
  - `adapters/fhir/validation.py`: official HL7 validator **7.0.7** (jar SHA-256 `f9beb1eb…`) run in `eclipse-temurin:21-jre@sha256:29a2…` with no terminology server. Reports keep the official result and a project **gate** (IG-invariant and unknown-profile warnings escalated to failures) separate.
  - CLI `python -m provenance list|export|validate`. Make targets `manifests export validate`.
  - Committed example outputs from the demo run:
    - `fhir/examples/demo-bundle.json` and `demo-graph.json`
    - `fhir/bundles/demo-transaction.json`
    - `fhir/validation/demo-validation-report.json`

- **Phase 3: Persistence**
  - `docker-compose.yml`: PostgreSQL 16.6 and HAPI JPA starter v9.0.0-1 (FHIR R4 4.0.1), both pinned by digest.
    - Health checks. HAPI is distroless, so its check is a compiled Java class (`infrastructure/hapi/healthcheck/Health.java`).
    - Persistent `pgdata` and `lucene` volumes.
    - Only `127.0.0.1:8090` is published, and the database sits on an internal network.
    - Request validation is enabled.
  - `infrastructure/hapi/application-l2vf.yaml`:
    - PostgreSQL connection.
    - The MCP endpoint is disabled.
    - The IG and its declared dependencies are loaded from local SHA-256-verified packages (`infrastructure/packages/packages.lock`, `scripts/fetch_fhir_packages.sh`).
    - Hibernate Search (Lucene) is enabled; it is required for terminology lookups (G-19).
  - `scripts/seed_hapi_terminology.py`: loads THO `v3-ObservationValue` unchanged from the pinned package and waits until AIAST validates. Without it HAPI rejects every AIAST-labelled resource (G-19).
  - `adapters/fhir/server.py`: stdlib client for transaction, read, paged search, `$validate` and bundle fetch. Searches send `Cache-Control: no-cache` to defeat HAPI's 60 s search reuse.
  - CLI and make targets:
    - `make up` / `make down`.
    - `make publish` refuses to publish unless the bundle passed the L1 gate and L2.
    - `make fetch` reads the resources back from HAPI and re-runs L2 on the server copy.
  - Committed server round trip: `fhir/bundles/demo-server-export.json`.
  - `docs/security.md`: security assumptions and known weaknesses.
- **Label support (AIAST Must Support, G-22/G-23)**
  - HAPI tests check that labels survive storage, that `_security` search returns AI outputs only, that an update cannot remove a label (HAPI carries labels across versions), and that unlabelled outputs are rejected only when they claim the profile.
  - The experimental profile package `life2vec-fhir.experimental#0.1.0` is built byte-reproducibly from `adapters/fhir/experimental_profiles.py` and loaded by both the validator and HAPI. See `docs/experimental-profiles.md`.

- **Phase 4: Knowledge generation**
  - `hypotheses/`: source-variable extraction independent of the model (11 exposures before the threshold, 3 follow-up outcomes, 1 negative control) and explicit statistics:
    - crude risk ratio (Katz CI, Fisher p) and Mantel–Haenszel risk ratio;
    - Benjamini–Hochberg correction and bootstrap AUC.
  - The engine:
    - k-means in embedding space, with k chosen by silhouette;
    - cluster outcome risk and feature enrichment;
    - a direct source-data test for each model-suggested pair;
    - outcome probes against bag-of-counts and age+sex baselines;
    - a ground-truth check against the planted relationships.
  - No LLM. Hypothesis text is templated, every hypothesis is labelled `exploratory - not validated`, and a test rejects causal wording.
  - An `analysis` execution manifest. `make hypotheses`, and `make demo` for the whole workflow from a clean state.
  - FHIR outputs:
    - source-data statistics as Observations (`final`; not AIAST until the Phase 6 IG review, now AIAST with an informant AI-Provenance, AD-39);
    - AI-derived findings and hypotheses as Observations (`preliminary`, AIAST, experimental profile, AI-Provenance), with hypotheses citing both kinds of evidence through `derivedFrom`;
    - a group-level RiskAssessment (`preliminary`, AIAST).
  - `docs/hypothesis-engine.md` covers method, results and interpretation. Demo outputs are in `docs/results/`.

- **Phase 5: Research interface**
  - `api/`: FastAPI service with every spec §11 endpoint, plus `/runs` (list), `/outputs` (list), `/fhir-resources` and the `/fhir/{type}/{id}` inspector.
    - Typed pydantic schemas. Unknown ids return 404; invalid requests return 422.
    - FHIR reads, Provenance search and the provenance graph are **delegated to HAPI**. The graph is built by traversing references and reverse Provenance.
  - Background jobs (`api/jobs.py`): CLI subprocesses run serially, because upstream changes the working directory. States go queued → running → succeeded/failed, stored in SQLite, with step logs and linked manifest run ids.
    - Training: train + evaluate.
    - Inference: embed → hypotheses → export → validate → (publish → fetch).
  - CLIs accept `--var` (workspace root). `train --evaluate`. `provenance validate`/`publish`/`fetch` default to the latest export.
  - `frontend/`: React 18.3.1 + TypeScript 5.5.4 + Vite 5.4.10 (exact pins, `package-lock.json`). TypeScript runs in strict mode.
    - Views: model registry and detail (model card, evaluation, training history), dataset registry (synthetic notice, source domains, relationships, limitations), execution registry (job forms, live polling, manifests), hypothesis explorer, provenance explorer (SVG graph by derivation depth; AI-asserted nodes highlighted; manifest-only edges dashed) and FHIR inspector.
    - The inspector shows type, id, profiles (experimental ones flagged), references, security labels with meaning, L1 issues for the resource, L2 violations, and raw JSON.
  - **The AIAST label is shown wherever an AI-asserted resource appears** (consumer Must Support obligation, G-22).
  - `make ui`, `make api`. `make setup` installs frontend dependencies.
  - Fix: the engine had written infinite risk ratios as `Infinity` (invalid JSON). Output is now strict JSON (non-finite → null), with a test.

- **Phase 6: Scientific evaluation** (results: `docs/evaluation.md`; raw: `docs/results/evaluation-*.json`)
  - `evaluation/`, run with `make evaluation` (also `python -m evaluation {completeness|interoperability|governance|reproducibility|all}`):
    - `completeness.py`: for each AI output, the producing run's spec §7 values are looked up in the resources reachable through FHIR references. Each value is classified as structured, convention, free-text, attachment or absent. Spec §9 chain reachability is checked as well.
    - `reproducibility.py`: two full pipeline replicates from empty workspaces, compared by file hash, manifest field and FHIR resource.
    - `interoperability.py`: L1 validator on the export and on the HAPI copy, round-trip comparison, and standard searches (`Provenance?target=`, `_security`, `Device?identifier=`).
    - `governance.py`: gap G-12 experiment. Variants for responsibility, access restriction, label basis and authorisation are validated by the HL7 validator and HAPI `$validate` against a control. It also includes a small-cell output-control screen.
  - **Defect fixed:** the model version was derived from the training run id, while the Device id came from the checkpoint hash. Identical retrainings gave one Device two versions. The version is now `{name}-{checkpoint_sha256[:8]}` (AD-36).
  - Gap analysis completed: G-12 investigated, G-26–G-28 added, a verdict for every gap, and Q6 and Q7 resolved.
  - `docs/security.md`: Statistics Denmark deployment requirements, with sources, marked for confirmation with DST.
  - `make examples` refreshes the committed example bundles and results from the latest demo.
  - **G-26 fixed (identity rule, AD-38):**
    * Content-keyed resources carry content facts only. The AI-Device no longer has `manufactureDate` or the wrapper commit. The model card has no run ids, dates or run links; a run-scoped "model card generation" Provenance links it instead.
    * The dataset and embeddings DocumentReferences are keyed by their runs.
    * The preprocessing run id is created once per cache.
    * The wrapper commit and dirty state are separate `Device.version` entries.
    * Version-specific Provenance targets were tried first: HAPI 9.0.0 silently strips reference versions, with or without `auto_version_reference_at_paths` (probed on throwaway resources; config reverted).

- **Phase 7: Clinical data from Synthea, steps 1–3** (`docs/synthea.md`)
  - `data/synthea/`: pinned Synthea v4.0.0 (jar SHA-256 checked), run offline in the pinned Java container with fixed seeds and a fixed end date (`-e`); conversion to the `synthea-clinical/1` schema **from the FHIR bundles** (Synthea's CSV export dropped rows); system-tagged codes; a `RESOURCE_ID` on every event; a SHA-256 index of the FHIR bundles. Reproducible across workspaces (same dataset checksum).
  - Token sources chosen by dataset schema; `configs/synthea.json`. The model trains on clinical histories.
  - `hypotheses/patient_risk.py` (chosen by schema): out-of-fold patient-level predictions against baselines.
  - FHIR: one RiskAssessment per Synthea Patient, each with an AI-Provenance citing every input resource the model read (IG use case 4). `data/synthea/load.py` loads the inputs into HAPI (hash-checked, idempotent, HTEST-labelled).
  - L2-REF accepts references to input records listed in the checksum-verified dataset.
  - `make synthea`, `make synthea-load`, `make demo-synthea`.

## Demonstration results (actually executed, 2026-12-11, Apple M4, CPU)
Dataset `synthetic-registry-n1000-s42`, checksum `e288529a…`. Config `configs/demo.json`.

| Item | Value |
|---|---|
| Vocabulary size | 117 |
| Parameters | 90.1 K |
| Training time (5 epochs) | about 13 s |
| val_loss, epoch 0 → 4 | 3.34 → 2.92 |
| Test MLM top-1 accuracy | 0.221 (unigram baseline 0.175; 881 masked tokens, 150 persons) |
| Test SOP accuracy | 0.893. **This is about the majority-class rate (90% "original order"), so the SOP head has learned nothing meaningful.** |
| Checkpoint SHA-256 | `5aa23fb5…`, identical across 3 separate training processes, including one from a cleared cache |

These numbers describe a tiny model trained on synthetic data. They say nothing about the published life2vec model.

Phase 2 rerun from an empty `var/` through `make data train evaluate infer export validate`:
* The checkpoint and embedding hashes are identical to the Phase 1 run.
* **L1 (validator 7.0.7, IG 1.0.0): 0 errors, 1 warning** (the G-16 PurposeOfUse binding). Official conformance PASS, gate PASS.
* **L2: 0 violations.**

Phase 4: `make demo` from a clean `var/` in **55 s**:
* Same checkpoint (`5aa23fb5…`) and embeddings (`f06fac1e…`) hashes as before.
* 9 hypotheses. Two-cluster embedding space.
* L1: 0 errors and 143 warnings, all explained (117 UCUM not checkable offline; 24 Observation performer best practice, G-25; 2 G-16). Gate PASS. L2 PASS.
* HAPI: 47 resources stored. Server copy passes L2.

Phase 4 demo run (details in `docs/hypothesis-engine.md`). These are **pipeline checks on simulated data**, not findings about life2vec or real populations:
* The embeddings did no better than age+sex or bag-of-counts baselines (AUC 0.46–0.69; intervals overlap), as expected at this scale.
* **Recovered:** R3 (age → SYN_D03), found by both the model and the source data. R4 (chronic → inpatient) was found only by the direct source test.
* **Not recovered:** R1 (unemployment → SYN_D07). This is expected: its 12-month window mostly falls after the threshold.
* **Model pattern not supported by the source data:** H-02 (recent unemployment → SYN_D03; RR 0.71, q = 1.0). The direct comparison catches it.
* **Negative control:** N1 is not supported.

Phase 3 demo, from empty Docker volumes (`docker compose down -v && make up`):
* Stack healthy with terminology seeded in about 66 s.
* `make publish`: 18 resources stored (201 Created, 200 on republish).
* `make fetch`: server copy passes L2 (0 violations).

Phase 6 evaluation (`make evaluation`, 2026-12-11, on the `make demo` lineage):
* **Completeness:** 26/26 AI-influenced outputs reach every applicable spec §9 step through FHIR references, on the export and on the HAPI copy. Of the 23 spec §7 fields, 4 reach FHIR in elements with HL7-defined meaning, and 4–5 in elements given meaning by project convention. 1 is in free text only, and 12–14 are only inside attached manifests. By value: 88–89 % attachment only.
* **Reproducibility:** two replicates (35–42 s each) gave identical dataset, vocabulary, checkpoint (`5aa23fb5…`), embeddings (`f06fac1e…`), metrics and evidence. `hypotheses.json` differs only in `analysis_run_id`. FHIR: 41 of 49 ids are run-scoped. The 8 shared ids have identical content, after the G-26 fix (before it, 7 of 12 differed).
* **Interoperability:**
  * L1 0 errors and 132 warnings on both the export and the HAPI copy: 129 UCUM not checkable offline, 3 G-16.
  * Round trip 49/49 identical.
  * Provenance by target (`agent-role`) 26/26, `_security` 26/26, use case 3 (`Provenance?agent=`, `Observation?device=`) complete, and checkpoint-identifier lookup exact.
  * The IG's own `Provenance?…&reason=AIAST` query is rejected with 400; the parameter does not exist (G-29).
  * HAPI `$validate` rejects the stored, unmodified AI-Provenance that its own request validation accepted on write (G-27).
* **G-12:** sponsor, onBehalfOf + policy, R + RESCOMPT + NOREUSE + NORDSCLCD labels, DS4P label-basis extensions, and a Contract entity all validate, with no new issues against the control. The semantic gaps are listed in G-12. No code exists for non-consent GDPR legal bases (G-28).

**IG narrative review (Phase 6, after the user asked for a reread of hl7.org/fhir/uv/aitransparency):** the mapping had been built mainly from the package's StructureDefinitions. Reading requirements, guidance, use cases, futures and the examples led to these changes:
* G-22 corrected: the IG mandates the label in narrative; no profile enforces it.
* Source statistics labelled AIAST, with an informant AI-Provenance (G-24, AD-39).
* An AI-Device for the learned analysis components (G-10, AD-40).
* AI as `Observation.performer` through alternate-reference (G-25 resolved, AD-41).
* The AI Confidence extension on AI-derived findings (AD-41).
* L2 rules adapted: AI components fitted within a run need no model card; informant-only outputs need no inference manifest on their trace.
* G-29 (the `reason` search parameter does not exist) and G-30 (no way to state "no human review") added.

IG narrative recheck (`python -m evaluation ig`, `docs/evaluation.md` §0b):
* Every normative statement of the IG's requirements page is an automated check or an inspection item.
* Registry and Synthea exports: 9/9 automated checks pass, 0 fail.
* Added AI-Device `contact`, and `identifier` and `modelNumber` on the component Devices.
* New gap G-32: Must Support is never defined by the IG, and some AI-Device MS elements are medical-device semantics.

Comparison with Workflow Run RO-Crate (`python -m evaluation rocrate`, `docs/evaluation.md` §3b):
* The same registry lineage exported as a Process Run Crate 0.6. roc-validator 0.14.0 (pinned dev dependency): valid at REQUIRED level; 5 RECOMMENDED items unmet, including a validator quirk on microsecond timestamps.
* Structured fields: FHIR 4 of 23, RO-Crate 10–11. Values attachment-only: FHIR 90–91%, RO-Crate 9–10%.
* Of the differing fields:
  * 4 are robustly due to FHIR R4: run identifier, two checksums, dataset version;
  * 5 are standard limits that FHIR extensions could narrow to convention level;
  * 3 are this project's FHIR mapping;
  * 1 is mixed.

  None is unexplained (tested). Two matching rules were added after seeing the first results.

Phase 7 (Synthea, 226 patients, 2026-12-11):
* Dataset in about 30 s.
* Model (pipeline check): masked-token accuracy 0.184, against a unigram baseline of 0.191.
* Patient risk AUC 0.59 (0.50–0.67), against bag of counts 0.61 and age/sex 0.58 (pipeline check; intervals overlap, and the outcome follows Synthea's own rules).
* Export of 441 resources (41,063 input references): L1 0 errors / 218 warnings (13.4 min), L2 pass. Publish to HAPI 10.8 min (one transaction, republish); the server copy passes L2.
* 72,516 input resources loaded into HAPI.
* Use case 4 verified on HAPI (test).

## Remaining work
All six phases are implemented. Open items:

Phase 5 items still open:
* **The UI has not been checked visually in a browser.** Claude-in-Chrome browser tools were not enabled this session. Verified so far: strict TypeScript, a production build, `/ui/` serving, and every API call the UI makes (`tests/test_api.py`).
* There are no frontend unit tests.

Phase 2/3 items still open:
* The FHIR export step is not itself recorded as a run. The transparency layer's own code version is not captured in the resources it produces.
* Done in Phase 5: the REST API delegates FHIR reads and searches to HAPI.

Phase 7 open items: step 4 (linking Synthea patients to registry persons); the Phase 6 evaluation on the Synthea lineage; isolating the validator slowdown on large Provenance entity lists; batching patient-level publishes.

Phase 6 follow-ups (findings, not implemented):
* G-26 is fixed by the identity rule. Version-specific references would need a server that keeps them (HAPI would need custom configuration of its parser's reference-version stripping).
* G-27: understand why HAPI `$validate` does not resolve the AIagent discriminator.
* Output control (DST): the screen covers count components only. Derived statistics on small groups are not screened.
* Reproducibility was verified on one platform only.

## Architectural decisions
| ID | Decision | Rationale |
|---|---|---|
| AD-1 | life2vec-light becomes a git submodule at `third_party/life2vec-light`, used unmodified. Extensions are made by subclassing in `adapters/life2vec/`. | Spec: avoid upstream changes, pin revisions |
| AD-2 | Upstream code runs in a per-dataset working directory keyed by dataset SHA-256 | Upstream `DATA_ROOT` is CWD-relative and its caches don't check content (U1, U2) |
| AD-3 | Normative IG artifacts come from the published npm package, not from GitHub `main` | `main` is already 1.0.1-current |
| AD-4 | One AI-Device per trained checkpoint | Distinguishable model versions |
| AD-5 | Training Provenance uses base Provenance, not AI-Provenance | The target is a model, not AI-asserted data. `ai-target-aiast` would force an AIAST label on the Device. To be revisited (Q7). |
| AD-6 | SHA-256 values go in identifiers and manifests, never in `Attachment.hash` | R4 defines `Attachment.hash` as SHA-1 |
| AD-7 | Synthetic cohorts are represented as `Group`, with no per-person Patient resources | Data minimisation |
| AD-8 | Validation is reported in layers: L1 (HL7 validator) and L2 (application rules) | Spec §17 |
| AD-9 | Identifier namespace is configurable, default `http://example.org/life2vec-fhir` (confirmed by project owner 2026-12-11) | Do not invent official canonical URLs |
| AD-10 | Repository licence is MIT, matching upstream | Confirmed by project owner 2026-12-11 |
| AD-11 | Fix upstream defects by subclassing: U3 (scheduler), U13 (dataloader), U14 (background tokens), U20 (inference encoding) | Smallest documented extension. Upstream stays untouched. |
| AD-12 | Checkpoint format is `torch.save({"state_dict", "hparams"})`, not a Lightning `.ckpt` | Deterministic bytes (verified) and a minimal loader |
| AD-13 | Synthetic diagnosis, industry and region codes are placeholders (`SYN_D07`, `IND_03`, `R02`), never ICD-10, NACE or real geography | Avoids any appearance of real clinical coding |
| AD-14 | Training runs single-process on CPU with `deterministic=True`. Inference uses `model.eval()` and no augmentation. | Reproducibility, verified by checkpoint hash |
| AD-15 | FHIR resources are plain dicts, with the HL7 validator as the only conformance authority | The Python FHIR model libraries target R4B/R5, not 4.0.1 |
| AD-16 | Validator runs with `-tx n/a` (no terminology server) and `-allow-example-urls true` | Nothing is sent to external terminology services. The confirmed example.org namespace (AD-9) is otherwise an error. |
| AD-17 | The L1 **gate** escalates IG-invariant warnings (`ai-*`) and unresolvable-profile warnings to failures. The official result is reported separately. | Spec §17: fail on profile constraint violations. The IG itself defines `ai-target-aiast` as a warning (G-14). |
| AD-18 | The embedding vectors are not put in FHIR. An AIAST-labelled DocumentReference carries a summary with the file name and SHA-256. | Size, data minimisation, and no adequate R4 element (G-08) |
| AD-19 | Execution manifests are embedded byte-for-byte as DocumentReference attachments, with their SHA-256 in an identifier | Lets L2 detect tampering. `Attachment.hash` is SHA-1 only (G-18). |
| AD-20 | HAPI host port is 8090 (configurable through `L2VF_HAPI_PORT`) | Port 8080 is used by another local project (`vuvilo-adminer`) |
| AD-21 | FHIR packages are loaded into HAPI from local verified files, not fetched by HAPI | Pinning, offline start, integrity |
| AD-22 | THO `v3-ObservationValue` is seeded into HAPI, and Lucene is enabled | The only working way found to make HAPI accept the IG's AIAST label (G-19). A `Coding.version` workaround was tried and reverted once it was no longer needed. |
| AD-23 | The ResearchStudy is linked from DocumentReference through `context.related`, not the `workflow-researchStudy` extension | R4 core disallows the extension on DocumentReference (G-20) |
| AD-24 | The ResearchStudy id is scoped to its dataset | A shared id let one export overwrite another's enrollment. L2 caught this on a server round trip. |
| AD-25 | `make publish` is gated on L1 gate + L2 | Nothing non-conformant reaches the server through the supported path |
| AD-26 | EXPERIMENTAL project profiles `L2VF-AI-Output-{DocumentReference,Observation,RiskAssessment}` make AIAST 1..1 Must Support. AI outputs claim them, and the validator and HAPI load them. | Gap G-22, requested by the project owner. Marked draft/experimental and explicitly not HL7 (`docs/experimental-profiles.md`). |
| AD-27 | L2-AIAST-PROFILE requires every AI output to claim the experimental profile | A profile binds only when claimed |
| AD-28 | Hypotheses are produced only when the model-derived pattern **and** a direct source-data test are both reported, each with its own significance flag | A model pattern alone is not evidence (H-02) |
| AD-29 | **Superseded by AD-39.** Source-data statistics are not AIAST-labelled, even when AI suggested which pair to test | Their values are computed without AI. The AI influence is recorded on the hypothesis (G-24). |
| AD-30 | Probe AUCs use 5-fold cross-validation over all persons | The model saw only events before the threshold, never follow-up outcomes, so outcome labels are not leaked into the embeddings |
| AD-31 | The RiskAssessment is group-level (top quintile), with subject the cohort Group | There are no per-person Patient resources (AD-7) |
| AD-32 | API jobs run project CLIs as serial subprocesses, never in-process | Upstream changes the working directory (U1). Process isolation, observable logs. |
| AD-33 | The API serves the built UI under `/ui`; API paths stay at the root, as spec §11 lists them | One local process; no path conflicts |
| AD-34 | The provenance graph is drawn as plain SVG, not with a graph library | No extra dependency (cytoscape has no bundled types). Columns by derivation depth make the lineage readable. |
| AD-35 | Inspector validation refers to the exported (pre-publication) bundle and says so. The resource itself is read from HAPI. | L1 is run on exports, never on the stored copy, so the UI must not imply otherwise |
| AD-36 | The model version is `{model_name}-{checkpoint_sha256[:8]}` | Same id and same version for the same bytes. Previously keyed by training run id (found by the Phase 6 reproducibility run). |
| AD-37 | G-12 is evaluated with clearly marked placeholders (organisation, authorisation, legal-basis code), never real bodies or approvals. R4 `Consent` is not used for registry research. | Do not fabricate institutions or authorisations. `Consent` is defined as a healthcare consumer's choices. |
| AD-38 | Identity rule: a resource keyed by content (checkpoint, dataset id, software version) carries content facts only. Facts about an execution go on resources keyed by that execution. | G-26: a reproduction must add records, never rewrite the ones earlier Provenance points at. Version-specific references, the R4 remedy, are stripped by HAPI 9.0.0. |
| AD-39 | Source-data statistics are AIAST-labelled. Their AI-Provenance names the AI systems as `informant` and the non-AI engine as `performer`, and a note says the value is computed without AI. | IG requirements: "influenced by AI in any way SHALL carry the appropriate label"; recorded Provenance "SHALL conform to the AI Provenance profile" (G-24) |
| AD-40 | The learned analysis components (k-means, logistic probes) are an AI-Device and a second AI agent; the statistics code stays a non-AI Device | The IG's broad definition of AI and the `Machine-Learning-Models` code (G-10) |
| AD-41 | AI Observations name their producer in `performer` through `alternate-reference` and keep `device` → foundation model. AI-derived findings carry `AIconfidence.valueRange` (95% CI). | The IG's own examples (`Observation-glasgow`, `Observation-f206`) and use case 3 (`Observation?device=`) |
| AD-42 | Synthea event tables are built from its FHIR bundles, not its CSV export | The CSV export dropped rows under multi-threading (8,501 vs 8,521 conditions); FHIR was byte-identical and complete. It also gives each event its FHIR resource id. |
| AD-43 | Synthea codes carry their code system in the value (`SCT_`, `ICD10_`, `CDT_`, `RXN_`, `CVX_`); unknown systems stop the converter | Categories mix systems; upstream's vocabulary sort fails on mixed int/str parts |
| AD-44 | Patient-level AI-Provenance lists every input resource the model read for that patient | IG: "Provenance can reference all the data given to the AI system"; enables use case 4. Cost: slow validation and publishing (docs/synthea.md §4). |
| AD-45 | Synthea inputs are loaded with `PUT Type/<uuid>` and an added HTEST label, after a hash check | Idempotent, ids equal the model's RESOURCE_IDs, explicit synthetic labelling (spec §16) |

## Technical blockers
| ID | Blocker | Needed for | Status |
|---|---|---|---|
| B-1 | Only Python 3.9.6 on the host | Phase 1 | **Resolved:** `uv` 0.13.14 with Python 3.11.7 |
| B-2 | No Java runtime | Phase 2 (HL7 validator) | **Resolved:** the validator runs in a pinned `eclipse-temurin` container |
| B-3 | The Docker daemon is not running | Phases 2–3 | **Resolved:** Docker Desktop (already installed) started. Engine 29.9.2, arm64, 10 CPUs, 7.7 GiB for containers. `hello-world` ran. |

## Test results
`uv run pytest -q`, 2026-12-11, Phase 7 steps 1–3 the RO-Crate comparison and the IG recheck (HAPI running): **139 passed**, 0 failed, 0 skipped, in about 7.5 min.

- `tests/test_synthea.py` (8, Docker; tiny Synthea cohort):
  * deterministic conversion;
  * every event points at a resource in its patient's bundle;
  * code-system tagging, and rejection of unknown systems;
  * unknown schemas have no token sources;
  * patient outputs cite exactly the inputs the model read, with no outcome leakage;
  * L2-REF accepts only listed, verified inputs;
  * a modified dataset is rejected;
  * use case 4 on HAPI.

- IG review tests:
  * `test_hypotheses.py`: source statistics labelled with an informant AI-Provenance; AI findings carry confidence and an AI performer.
  * `test_hapi.py`: the IG's `reason` discovery query is rejected (G-29), while `agent-role` works; use case 3 model discovery.

- `tests/test_evaluation.py` (10: one Docker, one running two full tiny replicates for G-26):
  - the model version is derived from the checkpoint;
  - every AI output traces back through the full §9 chain, with no §7 value absent;
  - completeness detects a broken chain, including the redundant path through the model card;
  - conservative matching: short values need a matching key, and codes never match;
  - the round-trip comparison ignores server meta and label order but catches real changes;
  - two identical workspaces compare as identical;
  - the G-12 variants use placeholders and base elements only;
  - the small-cell screen flags a count below 3;
  - with the validator, no G-12 variant introduces an L1 error;
  - **two complete replicates share resource ids only with identical content** (G-26).
- `tests/test_hapi.py::test_republishing_is_idempotent` now also asserts that an identical republish creates no new version.

Earlier phases (unchanged, 112):

- `tests/test_api.py` (17 cases from 11 test functions; earlier listed as 18 by mistake):
  - health, model/dataset/run/hypothesis/output registries, and 404s for every id route;
  - request validation (unknown dataset, invalid config, publish without export, empty body);
  - HAPI-backed output FHIR, provenance (the full lineage chain of 4 Provenance kinds) and graph;
  - the inspector (labels, profiles, L1 marked "not validated" when the export was never validated, L2);
  - **real background jobs**: training + evaluation, then inference + analysis, each reaching `succeeded` with linked manifests.
- `tests/test_hypotheses.py` gained a strict-JSON output test (17 tests).

- `tests/test_hypotheses.py` (16):
  - statistics against known values (RR, Mantel–Haenszel, BH, AUC);
  - **planted R4 recovered** from the source data (needs n = 10,000; n = 4,000 was underpowered);
  - **negative control N1 not detected** after BH correction (one nominal p = 0.034 among 3 tests at seed 21, shown to be chance);
  - exposures use only events before the threshold;
  - every required hypothesis field is present, with no causal wording;
  - the engine is deterministic and rejects tampered embeddings;
  - FHIR: source statistics were then not AI-labelled (changed in Phase 6, AD-39); AI outputs are AIAST, preliminary and profiled; hypotheses cite AI and source evidence; Provenance is separate per kind; a hypothesis traces back to data generation.

Earlier suites (now covering the analysis resources as well):

- `tests/test_synthetic.py` (7): reproducibility, configurable size, manifest fields, modified-dataset detection, observation window, planted R1.
- `tests/test_life2vec_adapter.py` (10): split, U14 fix, temporal cutoff, unmasked inference encoding, checkpoint and manifest, reproducible training, repeatable inference, evaluation, tampered checkpoint, modified dataset.
- `tests/test_fhir_mapping.py` (23, including the dataset-scoped ResearchStudy):
  - Mapping: AI-Device, distinct model versions, model card sections, AIAST/HTEST placement, AI vs base Provenance, exact manifest bytes.
  - Manifests: write-once store, required fields, deterministic lineage.
  - Graph: trace from output back to data generation.
  - Valid bundle passes L2. Transaction uses PUT.
  - 7 L2 negative cases, a schema rejection, and a tampered manifest store.
- `tests/test_fhir_validation.py` (9, Docker): validator executed, plus layered detection of the valid bundle and 7 negative cases:

| Negative case | L1 official (errors) | L1 gate | L2 |
|---|---|---|---|
| valid bundle | pass | pass | pass |
| missing AIAST label (profile claimed) | **fail** (experimental profile, G-22). Before the profile: pass with a warning only (G-14). | fail | fail |
| missing AIAST label and profile claim | **pass** (warning only, G-14) | fail | fail |
| missing model reference | fail (AIagent slice) | fail | fail |
| unresolvable provenance target | **pass** (vacuous invariant, G-15) | **pass** | fail |
| incorrect profile URL | **pass** (warning only, G-17) | fail | fail |
| missing execution metadata | pass (opaque attachment) | pass | fail |
| invalid resource type | fail | fail | fail |
| tampered manifest checksum | pass (G-18) | pass | fail |
| modified dataset file | n/a | n/a | rejected before ingestion (`verify`, Phase 1 test) |

- `tests/test_hapi.py` (23, Docker + HAPI). The 4 label-support tests (G-22, G-23) cover labels surviving storage, `_security` search returning AI outputs only, an update being unable to remove a label, and a new unlabelled AI output being stored unlabelled. The other tests:
  - server is HAPI R4
  - the 3 IG profiles are installed
  - a transaction persists every resource
  - content round-trips intact (apart from security-label order, which HAPI changes)
  - Provenance search by target and by agent
  - training Provenance can be found from the model
  - the server copy passes L2
  - republishing is idempotent
  - storage persists across a container restart
  - server-side enforcement of the 7 negative cases:

| Negative case | HAPI 9.0.0 (request validation on) |
|---|---|
| missing AIAST (profile claimed) | rejected (422, experimental profile). Before the profile: **accepted and stored**. |
| missing AIAST and profile claim | **accepted and stored** (loophole; L2 catches it) |
| missing model reference | rejected (422) |
| unresolvable provenance target | rejected (400, referential integrity) |
| incorrect profile URL | rejected (422) |
| missing execution metadata | accepted |
| invalid resource type | rejected (422) |
| tampered manifest checksum | accepted |

Every case HAPI accepts is still caught by L2 (asserted in the test).

## Unverified assumptions
- U8: upstream behaviour with negative abspos. Avoided by design (all events fall on or after the reference date) and not tested.
- Determinism has only been verified on macOS arm64, CPU, with these exact package versions. It is **not** claimed across platforms or BLAS builds. `Deterministic-AI` will be used as the AIKind code, with that caveat in the model card.
- All of Q1–Q7 in `docs/implementation-plan.md` are resolved (Q5 in Phase 3, Q6 and Q7 in Phase 6):
  - Q1: the upstream pipeline runs under its pins, with workarounds U10, U13 and U21.
  - Q2: inference is bit-identical.
  - Q3: plain dicts.
  - Q4: yes. The validator resolves the `AIagent` profile discriminator inside a collection Bundle.
- The validator's package download (packages.fhir.org) is not verified against our pinned package SHA-256. Our own copy of the IG tgz was verified in Phase 0.
- How the original life2vec pooled person embeddings has not been checked. Our CLS and mean pooling are documented as our own extension.
- HTEST for synthetic non-health data: resolved in Phase 6 (Q6). It is the only test-data code; partial fit (G-02).
- With 1,000 persons, the post-threshold SYN_D07 outcome is rare (a few percent). Phase 4 will report achievable power honestly and may use a larger N.
