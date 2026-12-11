# Upstream analysis (Phase 0)

Inspected on 2026-12-11. Exact revisions are listed in [`upstream-pins.json`](../upstream-pins.json). Everything below comes from reading the pinned sources. Points that still need checking by running the code are marked **UNVERIFIED**.

## 1. carlomarxdk/life2vec-light @ `9a0ef7a`

### 1.1 What it is

A reduced version of the life2vec backbone with a dummy-data pipeline (about 3.5k lines of Python under `src/`). Its README says it has no bookkeeping, logging, experiment code or the paper's loss and metric functions, and no finetuning example. The README also notes that the data pipeline now lives on as a separate package, `tab2seq`. We do not use `tab2seq`, because the spec asks for life2vec-light.

### 1.2 Pipeline (from `simple_workflow.ipynb`)

| Step | Upstream class | File | Output (cached on disk) |
|---|---|---|---|
| Cohort and split | `UserPopulation(Population)` | `src/dataloaders/populations/users.py` | `data/processed/populations/{name}/population`, `.../data_split` (pickle) |
| Source tokenisation | `TokenSource` subclasses (`SyntheticLaborSource`, `SyntheticHealthSource`) | `src/dataloaders/sources/*.py` | `data/processed/sources/{name}/tokenized` (parquet) |
| Sentence assembly | `Corpus` | `src/dataloaders/datamodule.py` | `data/processed/corpus/{name}/sentences/{split}` (parquet) |
| Vocabulary | `CorpusVocabulary` | `src/dataloaders/vocabulary.py` | built from the **train** split only |
| Task / encoding | `MLM(Task)` | `src/dataloaders/tasks/pretrain.py` | MLM masking + SOP (sequence-order prediction) targets, augmentations |
| Batching | `L2VDataModule(pl.LightningDataModule)` | `src/dataloaders/datamodule.py` | HDF5 / parquet per split |
| Model | `TransformerEncoder(pl.LightningModule)` | `src/models/pretrain.py` | Performer encoder + MLM decoder + SOP decoder |

### 1.3 Input schemas expected by the bundled sources

| File | Columns |
|---|---|
| `users.csv` | `USER_ID, BIRTHDAY, SEX` (plus a leading pandas index column) |
| `synth_labor.csv` | `USER_ID, RECORD_DATE, CITY, OCCUPATION, INDUSTRY, INCOME` (INCOME is binned into 50 quantiles by `Binned`) |
| `synth_health.csv` | `USER_ID, RECORD_DATE, DIAGNOSIS, PATIENT_TYPE` |

Token prefixes are applied in `tokenized()`, for example `OCC_`, `CITY_`, `IND_`, `DIAG_`, `TYPE_`. The upstream dummy data has 500 users.

### 1.4 Model

* `Transformer.forward(x, padding_mask)` returns per-token hidden states of shape `(batch, seq, hidden)`. The input `x` stacks `[tokens, abspos, age, segment]` along dim 1.
* The SOP decoder reads the hidden state at position 0 (the CLS token), `predicted[:, 0]`.
* **No person-level embedding API exists.** `Transformer.get_sequence_embedding` returns only the *input* embedding layer output, not encoder states. The original life2vec repo has a `pooled` option in `src/transformer/cls_model.py`. Exactly how it pools has not been confirmed (UNVERIFIED).
* Hyperparameters are passed as a plain dict (`hparams`) and saved by Lightning, which gives the model configuration for the model card.

### 1.5 Compatibility constraints and defects found

| # | Finding | Location | Impact | Planned handling |
|---|---|---|---|---|
| U1 | `DATA_ROOT = Path() / "data"` is relative to the **current working directory**, and every cache path is derived from it. | `src/dataloaders/serialize.py:29` | Concurrent or successive runs on different datasets can reuse stale caches. | The adapter runs each preparation inside an isolated, run-specific working directory, so no upstream change is needed. |
| U2 | Caching decorators (`save_parquet`, `save_pickle`) validate on stored *arguments*, not on input-data content. | `src/dataloaders/decorators.py` | A modified CSV with unchanged arguments may silently reuse cached tokens. | The workspace is keyed by dataset SHA-256, and the dataset checksum is verified before ingestion. |
| U3 | The LR scheduler is hard-coded: `OneCycleLR(epochs=30, steps_per_epoch=375)`. | `src/models/pretrain.py` `configure_optimizers` | Schedule semantics are wrong for other epoch or batch counts, and training raises once the step count goes past 11,250. | Subclass `TransformerEncoder` in our adapter and override `configure_optimizers` only. |
| U4 | No checkpoint, logging, metrics or seeding conventions (only the Lightning defaults). | – | No provenance metadata. | The adapter adds `seed_everything`, `ModelCheckpoint` and a metrics callback. |
| U5 | No person-embedding extraction. | `src/transformer/transformer.py` | Required for inference outputs. | Adapter extension: encoder hidden state at CLS (position 0), plus mean-pooling over non-padding positions. Both are documented as our extension, not upstream behaviour. |
| U6 | `Background.get_sentence` returns 4 × `[UNK]` when the background is missing but 3 tokens otherwise. | `src/dataloaders/types.py` | **Resolved (Phase 1):** reachable through the `p_sequence_hide_background` augmentation. It only changes the prefix length, because `clip_document` uses the same function, so it is harmless. | No action needed |
| U7 | `Corpus` computes AGE as `RECORD_DATE.year − BIRTHDAY.year`. The code comment says "NOT THE METHOD WE USED IN LIFE2vec". | `src/dataloaders/datamodule.py` | A known divergence from the paper. | Keep it and document it in the model card. |
| U8 | `Corpus.reference_date = "2020-01-01"`, `threshold = "2026-01-01"`. Abspos is measured in days from the reference date. | `src/dataloaders/datamodule.py` | Our synthetic timeline must be placed consistently. Behaviour with negative abspos is UNVERIFIED. | Make both configurable and record them in the manifest. |
| U9 | `requirements.txt` is only partially pinned (`pandas>=`, `performer-pytorch>=`, `matplotlib`, `pyarrow`, `torchmetrics` unpinned). The final line has no trailing newline. | `requirements.txt` | Not reproducible as published. | Our own lockfile pins every transitive dependency. |
| U10 | The code asserts `isinstance(result, dd.core.DataFrame)` with `dask==2024.4.1`. From dask 2024.3 onwards the dask-expr backend may be the default, and the legacy class check may then fail. | many | **Confirmed (Phase 1):** `SyntheticLaborSource.parsed()` raises `AssertionError`. | `adapters/life2vec/upstream.py` sets `dataframe.query-planning: False` before `dask.dataframe` is imported. |
| U11 | Python 3.11.7 (`.python-version`), torch 2.3.0, pytorch-lightning 2.3.3. | – | The host has only Python 3.9.6. | Provision Python 3.11 with `uv`. |
| U12 | Code is imported as the top-level package `src` (`from src.transformer...`). | all | Clashes with any other top-level package named `src`. | Add the vendored checkout root to `sys.path` inside the adapter only. Our own code never uses `src` as a package name. |

### 1.5b Additional findings from executing the code (Phase 1)

| # | Finding | Evidence | Handling |
|---|---|---|---|
| U13 | `get_dataloader` always passes `multiprocessing_context='fork'` when MPS is available. On Apple Silicon this raises `ValueError` with `num_workers=0`. | Smoke run on an M4 | `SeededDataModule.get_dataloader`: in-process loading with a seeded generator |
| U14 | **Background tokens are always `[UNK]`.** `Task.get_document` builds `Background("Male", 6, 1957)`, but `CorpusVocabulary` contains `MALE`, `MONTH_6`, `YEAR_1957`. | Upstream dummy data, unmodified code: prefix decoded as `[CLS] [UNK] [UNK] [UNK] [SEP]` | `RegistryMLM.get_document` formats the tokens. Guarded by `test_background_tokens_are_in_vocabulary`. |
| U15 | `serialize._jsonify` requires `Path` arguments to lie under the relative `DATA_ROOT`. Absolute input paths raise `ValueError`. | Adapter run | The verified dataset is copied into `<workdir>/data/rawdata/` |
| U16 | The caching decorators write the argument file before computing. A failed computation leaves an empty or corrupt cache that later raises `JSONDecodeError`. | Adapter run after an earlier failure | Workdirs are disposable (`make clean`). Never reuse a workdir after a failed preparation. |
| U17 | `CorpusVocabulary.year_range` defaults to 1945–1996. Later birth years become `[UNK]`. | Code reading | `year_range` comes from the config (1955–2000) |
| U18 | Upstream objects (vocabulary, population) load lazily from CWD-relative caches, so any call outside the workdir fails. | Adapter run | All upstream calls go through `upstream.workdir()`. The vocabulary size is captured during `prepare()`. |
| U19 | `align_document` always cuts sequences at the first event on or after `Corpus.threshold`, so **upstream already enforces temporal separation** of model input. Augmentation clips abspos to [0, 4329] days. | Code reading, plus `test_model_input_excludes_events_after_threshold` | The synthetic window is 2020-01-01 to 2027-12-31, with the threshold at 2026-01-01 |
| U20 | `MLM.encode_document` masks tokens and applies random SOP permutations even on the validation and test splits. | Code reading | `EmbeddingTask` for inference: no masking, no permutation, no augmentation |
| U21 | pytorch-lightning 2.3.3 imports `pkg_resources`, which recent setuptools releases removed. | Import error | Pin `setuptools==70.3.0` |

### 1.6 Integration decision

life2vec-light becomes a **git submodule** at `third_party/life2vec-light`, pinned to `9a0ef7a`. It is used unmodified. Every extension lives in `adapters/life2vec/` through subclassing and composition: new `TokenSource` subclasses for our synthetic sources, a `TransformerEncoder` subclass for the scheduler fix, and an embedding extractor. If an upstream patch ever becomes unavoidable, it will be stored as a `.patch` file under `third_party/patches/` and documented here.

## 2. SocialComplexityLab/life2vec @ `5601191`

This is the original, Hydra-configured code base. Its README says that data paths were redacted, and that weights and logs are only available through Statistics Denmark's Research Scheme. **It is used as a reference only.** We do not retrieve weights or data. It is useful for:
* identifying which features life2vec-light drops (finetuning heads, `cls_model.py` pooling, robustness and TCAV analyses), which is input for the model card's "differences from the published model" section
* confirming that the published model's knowledge and performance **cannot** be reproduced here.

## 3. HL7 AI Transparency on FHIR 1.0.0

Normative artifacts come from the published package `hl7.fhir.uv.aitransparency#1.0.0`, with its SHA-256 pinned. The GitHub `main` branch has already moved to `1.0.1-current`, so we use tag `1.0.0` (`f6aa9d9`) for narrative only.

### 3.1 Dependencies (from `package.json`)
`hl7.fhir.r4.core#4.0.1`, `hl7.terminology.r4#7.5.0`, `hl7.fhir.uv.extensions.r4#5.4.1`, `hl7.fhir.uv.security-label-ds4p#1.0.0`.

### 3.2 Profiles and extensions (exact canonical URLs)

| Artifact | Canonical | Base | Key constraints (differential) |
|---|---|---|---|
| AI Device | `http://hl7.org/fhir/uv/aitransparency/StructureDefinition/AI-Device` | Device | `type` 1..1 with pattern `AIdeviceTypeCS#Artificial-Intelligence`. Extensions `aiKind` (0..*) and `modelCardDescription` (0..*). MustSupport on identifier, manufacturer, manufactureDate, deviceName, modelNumber, version, owner, contact, url, safety. |
| AI Model-Card | `.../StructureDefinition/AI-ModelCard` | DocumentReference | `type` 1..1 with pattern `AIinputsCS#AIModelCard`. `category` 1..*, open slices `AImodelCardMD` (`AIinputsCS#AIModelCardMarkdownFormat`) and `AImodelCardCHAI`. `content` slice `MarkdownFormat` with fixed contentType `text/markdown`, and slice `CHAIformat` with `application/xml`. |
| AI Input Prompt | `.../StructureDefinition/AI-InputPrompt` | DocumentReference | `type.coding` closed slicing, exactly `AIinputsCS#AIInputPrompt`. Not applicable to us, because life2vec has no prompts. |
| AI Provenance | `.../StructureDefinition/AI-Provenance` | Provenance | `reason` 1..* with required slice `AIReason` = `v3-ObservationValue#AIAST`. `agent:AIagent` 1..* (discriminated by `who.resolve()` profile = AI-Device), with `type` 1..1 and `role:AIrole` = `AIdeviceTypeCS#Artificial-Intelligence`. Optional `agent:Humanagent` (Practitioner, PractitionerRole, RelatedPerson, Patient). `entity:modelCard` / `entity:inputPrompt` with role fixed to `derivation`. Invariant **`ai-target-aiast`**: `target.all(resolve().empty() or resolve().meta.security.where(system='http://terminology.hl7.org/CodeSystem/v3-ObservationValue' and code='AIAST').exists())` |
| AIKind extension | `.../StructureDefinition/aitransparency.AIKind` | Extension on Device | `valueCodeableConcept`, **preferred** binding to `AIdeviceTypeVS`. |
| modelCardDescription extension | `.../StructureDefinition/aitransparency.modelCardDescription` | Extension on Device | `valueReference(AI-ModelCard)` |
| AIconfidence extension | `.../StructureDefinition/AIconfidence` | Extension on Resource or Element | decimal, string, Quantity, Range, or CodeableConcept (required binding `certainty-rating|2.0.0`) |

### 3.3 Terminology

* **AIAST**: system `http://terminology.hl7.org/CodeSystem/v3-ObservationValue`, code `AIAST`, display "Artificial Intelligence asserted". The code is defined in THO (`v3-ObservationValue` 6.0.0 in `hl7.terminology.r4#7.5.0`) and is used in `meta.security` (see example `Observation/other-model-result`).
* **AIdeviceTypeCS** (`http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS`, v1.0.0, 32 concepts, hierarchical). Codes relevant to us: `Foundation-Models`, `Deep-Learning-Models`, `Deterministic-AI` / `Non-Deterministic-AI`, `Population-Health-and-Operations`, `AI-for-Structured-Clinical-Data`, `AI-for-Multimodal-Data`. **No code covers non-health (labour, education, income) data.** This is gap-analysis input.
* `AIdeviceTypeVS` includes the whole of AIdeviceTypeCS **except** the root `Artificial-Intelligence`.
* **AIinputsCS** (`http://terminology.hl7.org/CodeSystem/AIinputsCS`): `AIModelCard`, `AIInputPrompt`, `AIModelCardMarkdownFormat`, `AImodelCardCHAIformat`.
* Other THO codes we plan to use, all verified present in `hl7.terminology.r4#7.5.0`:
  * `v3-ActReason#HTEST` ("test health data": simulated or synthetic health data) for synthetic-data labelling
  * `v3-ActReason#HRESCH` (healthcare research)
  * `provenance-participant-type` (`author`, `performer`, `verifier`, `assembler`, ...)
  * `v3-DataOperation` (`CREATE`, `EXECUTE`, ...)
* Extensions-pack items confirmed in `hl7.fhir.uv.extensions.r4#5.4.1`:
  * `http://hl7.org/fhir/StructureDefinition/workflow-researchStudy` (contexts include Observation, RiskAssessment, DocumentReference)
  * `workflow-supportingInfo`
  * `workflow-relatedArtifact` (Observation).

### 3.4 Narrative guidance relevant to the design (`input/pagecontent/*.md` @ 1.0.0)

* Recommended creation pattern: a **transaction bundle** containing the targets, Provenance, DocumentReference and Device (`guidance.md`).
* The IG "does not define how AI use is determined". Labels are declarative assertions by the producing system (`index.md`).
* `future.md` acknowledges several limits:
  * `Provenance.entity.role = derivation` is used as a stand-in for the R5 `instantiates`.
  * **Cascaded / multiple AI models are not addressed.**
  * Guardrails are not addressed.
  * R4 resources cannot reference a Device as an active participant (`Observation.performer` etc.).

  These all feed into the gap analysis.

### 3.5 Validation implications

* The `AIagent` slice uses a `profile` discriminator on `who.resolve()`. The validator can only classify the slice if the referenced Device **resolves** and declares or conforms to AI-Device. So resources must be validated **inside a Bundle with matching `fullUrl`s**, or against a server that can resolve them.
* `ai-target-aiast` passes vacuously when a target cannot be resolved. Our application-level checks will be **stricter**: every target must resolve and must carry AIAST. This is reported separately from official conformance results.
* HAPI does not validate against IG profiles unless the packages are installed and validation is enabled. Phase 3 configures this explicitly and tests it with a negative case.

## 4. R4 base-spec constraints affecting the mapping

* `Attachment.hash` is defined as a **SHA-1**, base64 encoded. Our integrity hashes are SHA-256, so they cannot go in `Attachment.hash` without misusing the element. See the mapping doc and the gap analysis.
* R4 `Device.version` is 0..* (`type`, `component`, `value`). `Device.property` is 0..* (`type` CodeableConcept, `valueQuantity` / `valueCode`).
* R4 `Provenance.entity.role` is one of `derivation | revision | quotation | source | removal`.
* `RiskAssessment.subject` is required (Patient or Group).

## 5. Environment findings (host)

| Item | State | Consequence |
|---|---|---|
| Python | 3.9.6 only (system) | Need Python 3.11.7. Proposed: `uv` (not installed yet). |
| Java | not installed | The HL7 validator jar needs a JRE. Proposed: run it through a pinned Eclipse Temurin container, or install a JDK. |
| Docker | client 29.9.2, **daemon not running** | Blocks Phase 3 (HAPI + PostgreSQL) until Docker Desktop is started. |
| Node | v26.13.0 | Enough for the React frontend. |
| Hardware | Apple M4, 16 GB | The CPU demo is feasible. Training uses `accelerator="cpu"` by default for determinism. |
