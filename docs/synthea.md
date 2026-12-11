# Phase 7: clinical data from Synthea

Status: steps 1–3 implemented (2026-12-11).
* **Step 1:** Synthea as a pinned, reproducible data source.
* **Step 2:** a token source for clinical histories, and the model trained on them.
* **Step 3:** patient-level FHIR outputs on the Synthea patients, with Provenance citing every input record.

Step 4 (linking Synthea patients to registry persons) and a Phase 6 re-evaluation on this dataset are not done.

Everything here is **synthetic**. Synthea ([synthetichealth/synthea](https://github.com/synthetichealth/synthea), Apache-2.0) simulates US patients with real terminology codes. The predictions say nothing about real persons.

## 1. Data source (`data/synthea/`)

| Pin | Value |
|---|---|
| Synthea | v4.0.0 release jar, SHA-256 `ed43c20a…` (GitHub's recorded asset digest; re-verified on every run) |
| Runtime | the pinned `eclipse-temurin` 21 image already used for the HL7 validator, `--network none` |
| Run | `-s 42 -cs 42 -p 200 -r 20260101 -e 20260101 Massachusetts`; FHIR R4 export (base R4, not US Core); resource types Condition, MedicationRequest, Procedure, Immunization (+ Patient, Encounter); 12 years of history |

`make synthea` (about 30 s) writes `var/datasets/synthea-massachusetts-n200-s42`:
* **226 patients:** 200 alive and 26 who died before the end date.
* **Event tables** (`synthea-clinical/1`) for 2014-01-01 to 2025-12-31: 9,658 encounters, 5,696 conditions, 7,470 medication requests, 23,689 procedures and 3,641 immunizations.
* **Per-patient FHIR bundles** (86 MB), indexed with SHA-256.

**Reproducibility, as found rather than assumed:**
* **The end date must be pinned with `-e`.** With `-r` alone the simulation ends at the wall clock (`endTime` defaults to `System.currentTimeMillis()` in `Generator.java`), so the data would change every day.
* **Synthea's CSV export drops rows under multi-threading.** Two identically seeded runs gave 8,521 and 8,501 conditions, while the FHIR bundles were byte-identical and both contained 8,521. The event tables are therefore built from the **FHIR bundles**, sorted, and the CSV export is off. Two runs in separate workspaces now give the same dataset checksum (`6c253e1a…`).
* **Synthea keeps regenerating a slot until the patient is alive at the end date.** Slots where 1,000 attempts all died are dropped (2 of 200 in one trial). This is deterministic, and documented as a limitation.

**Real terminology turned out mixed:**
* "Conditions" are SNOMED CT (8,359) **and ICD-10** (162).
* "Procedures" are SNOMED CT (29,419) **and dental CDT** (2,586).

Each value therefore carries its system (`SCT_…`, `ICD10_…`, `CDT_…`, `RXN_…`, `CVX_…`), and an unknown system stops the converter. Upstream's vocabulary sort, which compares tokens part by part as int or str, failed on the untagged mix.

Every event row keeps the FHIR resource it came from (`RESOURCE_ID`). That is what lets step 3 cite inputs exactly.

## 2. Model (`configs/synthea.json`)
* **Token sources by dataset schema** (`adapters/life2vec/components.py::SOURCE_SPECS`). Tokens look like `DX_SCT_44054006`, `RX_RXN_…`, `PX_CDT_D0120`, `VX_CVX_…`, `ENC_EMER`.
* **Window and settings:** reference date 2014-01-01, threshold 2024-01-01, sequence length 256, birth-year tokens 1920–2026.
* **Pipeline check:** a vocabulary of 580 tokens and 4 s of training (5 epochs, CPU). Masked-token accuracy on the test split is 0.184, against a unigram baseline of 0.191.

At this size (226 patients) the model has learned no more than token frequencies. The run shows that the pipeline handles real clinical coding end to end, nothing about model quality.

## 3. Patient-level FHIR outputs
**Analysis** (`hypotheses/patient_risk.py`; `python -m hypotheses` chooses it by dataset schema):
* **Outcome:** an emergency or inpatient encounter from the threshold to the end date. 59 of 209 embedded patients (28%).
* **Prediction:** out-of-fold predicted probability per patient, from the person embedding. Observed outcomes are used for fitting and evaluation only; they never appear in an output.

| Predictor | Cross-validated AUC (95% bootstrap CI) |
|---|---|
| person embedding | 0.59 (0.50–0.67) |
| bag of counts | 0.61 (0.52–0.70) |
| age and sex | 0.58 (0.49–0.66) |

The intervals overlap, so these numbers cannot separate the embedding from the baselines. That is expected with 209 simulated patients and a toy model. Moreover, the outcome follows Synthea's care-seeking rules, so even a high AUC would only mean the model learned the simulator. What this step demonstrates is the FHIR side: patient-level AI outputs that are labelled, profiled, traceable to their exact inputs, and findable from those inputs.

**How to read the model numbers.** Accuracy, AUC and risk ratios here come from a toy-scale model (about 90 K parameters, 5 epochs) trained on a few hundred to a thousand *simulated* persons. They check that training, inference and analysis run and leave traceable records. They are not findings about life2vec, embedding-based models or any real population: the signal in the data is whatever the simulator put there (planted relationships in the registry generator, Synthea's disease and care-seeking modules), and the samples are too small to separate the model from simple baselines. The findings of this project are the provenance, interoperability and standards results.

**FHIR** (`provenance/lineage.py::_patient_risk_resources`). The export has 441 resources, mostly these:
* **209 RiskAssessments**, one per patient, each with `subject` = the Synthea `Patient` on the server, AIAST, and the experimental AI-output profile. Their `performer` is a probe AI-Device (`Machine-Learning-Models`), and their `basis` is the model-level finding.
* **209 AI-Provenances**, one per output. Agents: the foundation model and the probe. Entities: the model card, the embeddings, the analysis manifest, and **every input resource the model read for that patient**. That makes 41,063 references in total: median 144 per patient, maximum 3,182, and 0 for patients with only background tokens before the threshold.
* **One AI-derived finding:** the AUC against the baselines, with AI Confidence `valueRange`.

**Inputs on the server** (`make synthea-load`, `data/synthea/load.py`):
* All 228 bundles (72,516 resources) load into HAPI 9.0.0 with request validation on, in about 2.5 min. Each bundle is checked against its SHA-256 first.
* `POST` is rewritten to `PUT Type/<uuid>`, so loading is idempotent and server ids equal the events' `RESOURCE_ID`.
* Every input gets the **HTEST** label, because Synthea does not label its output as synthetic. This happens in memory; the files on disk are unchanged.

**Validation and integrity:**
* **L1** (HL7 validator 7.0.7): **0 errors**, 218 warnings (211 × G-16 PurposeOfUse, one per AI-Provenance; 7 × UCUM offline). Gate pass.
* **HAPI:** the 441 resources publish in one atomic transaction in **10.8 min**. This was measured on a republish of unchanged content, so it reflects validation and reference checks, not new writes; the first publish took about 15 min. All 441 read back in 2.8 s, and the server copy passes L2.
* **L2:** pass. **L2-REF** now accepts a reference outside the bundle only if it is a Patient or event resource listed in the dataset, and only after the dataset's checksum has verified. A reference to an unlisted patient fails, and so does every external reference when no manifest store is available to verify against.

**IG use case 4**, "discovery of output resulting from problematic inputs": `Provenance?entity=Condition/<id>` returns the AI-Provenance of the patient's RiskAssessment on HAPI (`tests/test_synthea.py::test_use_case_4_inputs_lead_to_outputs_on_hapi`). This was not testable with the registry data, which had no FHIR input records.

## 4. Findings
1. **Citing every input is what the IG describes, and it is expensive in practice.**
   * The HL7 validator took **13.4 min** for this 441-resource bundle, against about 1 min for the 49-resource registry export.
   * HAPI needed 10.8 min for the atomic transaction (republish; about 15 min the first time). The publish client timeout was raised to 30 min.
   * The likely cause is the AI-Provenance `entity` slices (modelCard, inputPrompt). They are discriminated by profile on `what.resolve()`, so every one of the 41,063 cited inputs is resolved and tested against the AI-ModelCard and AI-InputPrompt profiles. This has not been isolated by experiment.
   * Per-patient Provenance with full input lists does not scale without batching, or without citing inputs at a coarser grain (e.g. the patient's bundle as one DocumentReference).
2. **Real terminology mixes systems inside one clinical category** (ICD-10 among conditions, CDT among procedures). A tokeniser that assumes one system per table silently conflates codes, or fails as upstream did. This bears on G-07: no FHIR element describes the tokenisation, including how code systems were handled.
3. **Reproducible synthetic data needs more than a seed:** a fixed end date, and an export path that is actually deterministic (FHIR, not CSV, in Synthea 4.0.0).
4. **Labelling inputs:** synthetic clinical records arrive unlabelled. The spec's synthetic-data labelling had to be added at load time, so input integrity is checked by hash *before* the label is added.

## 5. Not done
* **Step 4:** linking Synthea patients to registry persons (mixed health and non-health histories).
* Re-running the Phase 6 evaluation on the Synthea lineage.
* Experimentally isolating the validator slowdown (finding 1).
* Batching the publish of patient-level outputs.
