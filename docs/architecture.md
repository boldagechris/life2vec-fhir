# Architecture

Status: designed in Phase 0 and implemented in Phases 1–6. Where the implementation departed from the design, the decision is recorded in `IMPLEMENTATION_STATUS.md` (AD-*).

## 1. Layers

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Knowledge layer   hypotheses/          embedding analysis, baselines,    │
│                                        candidate hypotheses + evidence   │
├──────────────────────────────────────────────────────────────────────────┤
│ Transparency layer provenance/  adapters/fhir/                           │
│   execution manifests (immutable) → model card → FHIR resources →        │
│   provenance graph → validation (HL7 validator + app-level checks)       │
├──────────────────────────────────────────────────────────────────────────┤
│ Model layer       adapters/life2vec/  third_party/life2vec-light (pinned)│
│   ingestion, tokenisation, training, checkpoint load, embeddings, eval   │
├──────────────────────────────────────────────────────────────────────────┤
│ Semantic layer    adapters/life2vec/sources.py  data/schemas/            │
│   variable → token mapping, binning, vocabulary (versioned)              │
├──────────────────────────────────────────────────────────────────────────┤
│ Data layer        data/synthetic/  data/manifests/                       │
│   deterministic synthetic population + dataset manifest (SHA-256)        │
└──────────────────────────────────────────────────────────────────────────┘
        API (FastAPI)  ── persists FHIR via ──>  HAPI FHIR (+PostgreSQL)
        Frontend (React/TS) ── reads ──> API (and FHIR JSON passed through it)
        Evaluation (evaluation/) ── measures ──> manifests, exports, HAPI, validator
```

The transparency layer **wraps** the model layer. The model layer has no dependency on FHIR. The run wrapper records what the model layer did. It does not instrument upstream internals.

## 2. Execution flow and records

Every step is a **run**. A run produces an immutable execution manifest (JSON). The manifest is written once, content-addressed (its SHA-256 is recorded), and opened read-only after that.

| Run kind | Inputs | Outputs | FHIR consequence |
|---|---|---|---|
| `data-generation` | generator config, seed | synthetic CSVs, dataset manifest | DocumentReference (dataset documentation) + base Provenance (not AI) |
| `preprocessing` | dataset manifest | token sources, vocabulary, splits | DocumentReference (preprocessing/vocabulary spec) + base Provenance |
| `training` | preprocessing outputs, hparams, seed | checkpoint, metrics | AI-Device (one per trained model version), AI-ModelCard, training manifest DocumentReference, base Provenance whose target is the Device |
| `evaluation` | checkpoint, test split | metrics | Evaluation results go into the model card and evaluation manifest. Does not create an AI output resource. |
| `inference` | checkpoint, input split | person embeddings (file) | AIAST-labelled DocumentReference (embedding artifact) + AI-Provenance |
| `analysis` | embeddings, source data | hypotheses, statistics | AIAST-labelled Observations (findings/hypotheses), optional RiskAssessment, AI-Provenance; ResearchStudy for context |

Run states for the API's background jobs are `queued → running → succeeded | failed`. Manifests are written only at a terminal state. A failed run still gets a manifest that records the error.

## 3. Identity and versioning

* **Run IDs**: UUIDv4.
* **Dataset ID**: `{name}@{version}` plus SHA-256 over a canonical, sorted listing of the data files and their hashes.
* **Model version**: the checkpoint's SHA-256 is the identity. The human-readable version is `{model_name}-{checkpoint_sha256_prefix}`, so different checkpoints are always different FHIR Devices, and a training run that reproduces an existing checkpoint byte for byte yields the same Device and version (Phase 6; it was previously keyed by the training run id, which gave one Device two versions). Each training run still has its own manifest and Provenance. More generally (AD-38, gap G-26): a resource keyed by content carries content facts only, and facts about an execution go on resources keyed by that execution, so a reproduction adds records instead of rewriting them.
* **Code version**: git commit of this repository (marked `dirty` if the worktree is modified) and the pinned submodule commit.
* **Namespace**: all identifier systems use a single configurable base, `L2VF_ID_BASE`, default `http://example.org/life2vec-fhir`. The `example.org` default is deliberate. These identifiers are prototype-local and are **not** official or resolvable canonical URLs.

## 4. Storage

| What | Where | In Git? |
|---|---|---|
| Synthetic CSVs, dataset manifests | `var/datasets/{dataset_id}/` | no (regenerable). One small fixture dataset is committed for tests. |
| Upstream caches (parquet/HDF5) | `var/work/{dataset_sha}/data/...` (the CWD for upstream code, see U1) | no |
| Checkpoints, embeddings | `var/models/`, `var/outputs/` | no |
| Execution manifests | `var/manifests/{run_id}.json` (written read-only) | no |
| Run index for the API | SQLite `var/app.db` (application state, not FHIR) | no |
| FHIR resources | generated to `var/fhir/`, persisted in HAPI (PostgreSQL) | committed examples only under `fhir/examples/` |

Running everything from `var/` keeps generated artifacts and checkpoints out of Git.

## 5. Provenance graph

There are three distinct kinds of provenance. They are never merged into one Provenance resource.

1. **Source-data provenance**: the generator produced the dataset. This is not AI, so it uses base Provenance.
2. **Training provenance**: dataset + preprocessing + hparams → trained model (Device). This uses base Provenance. The target is a Device, and a Device is not "AI-asserted data", so the AI-Provenance `ai-target-aiast` invariant would be semantically wrong here. See `fhir-mapping.md` §5.
3. **Inference/analysis provenance**: the model (Device) produced the outputs. This uses **AI-Provenance**, and its targets carry AIAST.

Traversal from a research output:

```
Observation (hypothesis, AIAST)
  └─ Provenance [AI-Provenance, analysis]
       ├─ agent:AIagent → Device (model vN) ──modelCardDescription→ DocumentReference (AI-ModelCard)
       ├─ entity → DocumentReference (embedding artifact, AIAST)
       │            └─ Provenance [AI-Provenance, inference] → Device (model vN), entity → dataset doc
       └─ entity → DocumentReference (analysis manifest)
Device (model vN)
  └─ Provenance [base, training]  (found by Provenance?target=Device/…)
       ├─ entity(source)     → DocumentReference (training dataset manifest)
       │                         └─ Provenance [base, data-generation]
       ├─ entity(derivation) → DocumentReference (preprocessing/tokenisation spec + vocabulary)
       └─ entity(derivation) → DocumentReference (training execution manifest)
```

Relationships that FHIR R4 cannot express adequately are kept in the execution manifests and listed in `fhir-mapping.md` §8. Examples: the train/val/test split membership, and checkpoint SHA-256 vs. `Attachment.hash` SHA-1. The JSON graph export (`GET /outputs/{id}/graph`) combines both sources and labels every edge with its origin (`fhir` or `manifest`).

## 6. Validation layers

| Layer | Tool | Meaning of a pass |
|---|---|---|
| L1 FHIR conformance | Official HL7 validator CLI, pinned, with IG `hl7.fhir.uv.aitransparency#1.0.0` | Resources conform to R4 + IG profiles |
| L2 Application provenance rules | `provenance/checks.py` (ours) | Stricter project rules: targets resolvable, AIAST present on every AI output, manifest checksums match, a training Provenance exists for every Device used in inference, ... |
| L3 Server behaviour | HAPI configured with the IG package, plus a negative test | The server rejects or flags a non-conformant resource |

Reports keep L1 and L2 separate. A result is reported only if that validator actually ran. Every result stores the validator version and its raw output.

## 7. Security posture (local prototype)

* Binds to `127.0.0.1` only (HAPI on port 8090 by default, configurable through `L2VF_HAPI_PORT`). No telemetry. No external AI APIs. PostgreSQL sits only on an internal Docker network. HAPI also joins an egress network so its port can be published. See `docs/security.md`.
* Synthetic data only. Every generated resource carries `meta.security` `v3-ActReason#HTEST`, plus a `meta.tag` and narrative stating that it is synthetic.
* Credentials go in `.env`, which is git-ignored. `.env.example` holds placeholders.
* Access control is out of scope while the service runs local-only. An auth hook in the API is a requirement before any non-local deployment (see `docs/security.md`, Phase 6).
