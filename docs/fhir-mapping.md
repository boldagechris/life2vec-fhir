# FHIR mapping (R4 4.0.1, AI Transparency IG 1.0.0)

Status: Phase 0 design. All profile URLs and codes are copied from the published packages listed in `upstream-pins.json`. Choices that interpret the specification, rather than follow an explicit IG rule, are marked **[interpretation]**.

Abbreviations used below:
* `AIT` = `http://hl7.org/fhir/uv/aitransparency/StructureDefinition/`
* `THO-OV` = `http://terminology.hl7.org/CodeSystem/v3-ObservationValue`
* `THO-AR` = `http://terminology.hl7.org/CodeSystem/v3-ActReason`
* `BASE` = the configurable identifier namespace `L2VF_ID_BASE` (prototype-local, not an official canonical)

## 1. Labels applied to resources

| Label | Coding | Applied to |
|---|---|---|
| AI asserted | `meta.security` = `THO-OV#AIAST` "Artificial Intelligence asserted" | Every resource whose content the model produced or influenced: embedding artifact DocumentReference, model-derived Observations, RiskAssessment |
| Synthetic | `meta.security` = `THO-AR#HTEST` "test health data" **[interpretation]**. HTEST is defined for synthetic health data used for testing. Here it also covers synthetic non-health variables (see gap G-02). | **All** generated resources |

The label and the Provenance are complementary. The label says *that* AI was involved. The Provenance says *how*.

## 2. Model → `Device` (profile `AIT/AI-Device`)

One Device per distinct checkpoint (id derived from its SHA-256). Since Phase 6 it carries facts about the model only, never about the run that trained it (gap G-26):

* **Content-keyed resources** carry model or data facts only: the AI-Device, the model card, the software Devices, the Group and the ResearchStudy.
* **Run-scoped resources** carry everything about an execution: manifests, dataset, preprocessing and embeddings DocumentReferences, Provenance, and the analysis outputs.
* **Effect:** a reproduction adds records and never rewrites existing ones.

| Element | Value |
|---|---|
| `meta.profile` | `AIT/AI-Device` |
| `type` | `http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS#Artificial-Intelligence` (fixed by the profile pattern) |
| `extension:aiKind` (0..*, preferred binding) | `Foundation-Models` (architecture class). `Population-Health-and-Operations` (scenario). `AI-for-Structured-Clinical-Data` (data type: health part only, see G-02). Behaviour: `Deterministic-AI` vs `Non-Deterministic-AI` will be chosen from a Phase 1 repeatability test of inference. It will not be assumed. |
| `extension:modelCardDescription` | Reference → AI-ModelCard DocumentReference |
| `identifier` | `{system: BASE/model-version, value: <model_version>}`. `{system: BASE/identifier/sha256, value: <checkpoint-sha256>}` **[interpretation]**: a content-derived identifier, not an integrity proof. (Phase 2: a project-local system replaced the `urn:sha256:` URN idea, to avoid implying a registered URN namespace.) |
| `deviceName` | `{name: "life2vec-fhir synthetic encoder", type: model-name}` and `{name: <model_version>, type: other}` |
| `manufacturer` | Developer of this prototype (configurable). Upstream authorship is credited in the model card, not here. |
| `modelNumber` | Architecture identifier, e.g. `life2vec-light TransformerEncoder (Performer, MLM+SOP)` |
| `version` | `[{type.text: "model", value: <model_version>}, {type.text: "life2vec-light commit", value: "9a0ef7a…"}]`. The wrapper commit of a training run is a run fact: it is on the pipeline software Device that is the training Provenance's agent. |
| `manufactureDate` | **Not set**, although Must Support in AI-Device: the same checkpoint may be produced by several training runs. Training times are in the training Provenance's `occurredPeriod`. |
| `property` | Selected hyperparameters (`n_encoders`, `hidden_size`, `vocab_size`, `max_length`) as `type.text` + `valueQuantity`. Semantic adequacy is weak (G-05). |
| `contact` | The project's issue tracker as a `url` ContactPoint (Device.contact: "responsible for the device ... used for troubleshooting"). |
| `url` | **Not set.** R4: "a network address on which the device may be contacted directly"; the model is not a network service (G-32). |
| `safety` | **Not set.** R4: safety characteristics of a medical device (e.g. latex); does not apply (G-32). |
| `owner` | **Not set.** It needs an Organization responsible for the device, and none is invented (G-32). |

## 3. Model card → `DocumentReference` (profile `AIT/AI-ModelCard`)

| Element | Value |
|---|---|
| `type` | `http://terminology.hl7.org/CodeSystem/AIinputsCS#AIModelCard` |
| `category` | `AIinputsCS#AIModelCardMarkdownFormat` (slice `AImodelCardMD`) |
| `status` | `current` |
| `content[MarkdownFormat].attachment` | `contentType: text/markdown`, `data`: base64 of a Hugging Face-style model card. The card's YAML front-matter holds structured fields. Sections: intended use, training data, architecture, evaluation, limitations, bias considerations, appropriate/inappropriate uses, ownership/development, version info, upstream attribution, and an explicit statement that the model is trained on synthetic data and does not reproduce the Danish life2vec model. |
| `context.related` | **Not set** (Phase 6). The card is keyed by the checkpoint, so links to particular runs would be overwritten by a reproduction. A run-scoped base Provenance ("model card generation") targets the card, with the training and evaluation manifests as entities. |
| `meta.security` | HTEST. Not AIAST: humans and templates write the card, not the model. |

## 4. Other DocumentReferences (base R4, no IG profile)

These are not IG profiles. The IG defines no profile for datasets or manifests. The `type` uses `text` only, because no suitable standard code was found and we do not invent codes (G-06).

| Document | `type.text` | content | AIAST? |
|---|---|---|---|
| Dataset documentation | "Synthetic dataset manifest" | `application/json` (dataset manifest) | no |
| Preprocessing/tokenisation spec | "Tokenisation and vocabulary specification" | `application/json` (token-source config + vocabulary TSV hash) | no |
| Execution manifest (per run) | "AI execution manifest (training / inference / analysis)" | `application/json` | no. Its subject is the execution, and it is not model output. |
| Embedding artifact | "Person embeddings (model output)" | `application/x-npy` by URL to the API, or a summary JSON inline | **yes** |

SHA-256 values are carried **inside** the JSON payloads and in `identifier` (system `BASE/identifier/sha256`) **[interpretation]**. They are not put in `Attachment.hash`, because R4 defines that element as SHA-1 (G-04).

## 5. Provenance

| Activity | Profile | target | agent | entity | reason | activity |
|---|---|---|---|---|---|---|
| Data generation | base Provenance | dataset DocumentReference | Device (non-AI: generator software) `type: author` | – | `THO-AR#HTEST` | `v3-DataOperation#CREATE` |
| Preprocessing | base | preprocessing-spec DocumentReference | Device (pipeline software) | dataset doc (`source`) | `THO-AR#HRESCH` | `CREATE` |
| Model card generation | base | model card DocumentReference | Device (pipeline software) | training manifest (`source`), evaluation manifest (`source`) | `HRESCH` | `CREATE`, text only |
| Training | base **[interpretation]**. The target (Device) is a model, not AI-asserted data, so applying `ai-target-aiast` would mislabel the Device. | Device (model vN) | Device (training software) `type: performer`. Optional Humanagent (operator). | dataset doc (`source`), preprocessing spec (`derivation`), training manifest (`derivation`) | `HRESCH` | `CREATE`, text "model training" (no standard code, G-03) |
| Inference | **AI-Provenance** | embedding DocumentReference(s) (AIAST) | `AIagent`: Device (model vN), `type: author`, `role: AIdeviceTypeCS#Artificial-Intelligence` | model card (`derivation`, slice `modelCard`), input dataset doc (`source`), inference manifest (`derivation`) | `AIAST` (required slice) + `HRESCH` | `CREATE` |
| Analysis / hypotheses | **AI-Provenance** | AI findings, hypotheses, RiskAssessment (AIAST) | Two `AIagent`s, `type: author`: the foundation model Device, and the analysis-models AI-Device (k-means, logistic probes; `Machine-Learning-Models`, G-10). The non-AI engine Device as `type: assembler`. | model card (`derivation`), embedding doc (`source`), dataset doc (`source`), analysis manifest (`derivation`) | `AIAST` + `HRESCH` | `CREATE` |
| Source-data statistics | **AI-Provenance** (the IG: recorded Provenance of AI-influenced resources SHALL conform to it) | source-statistic Observations (AIAST) | Non-AI engine Device `type: performer`. Both AI Devices as `AIagent` with `type: informant`: they chose which tests to run, but did not compute the values (G-24). | dataset doc (`source`), analysis manifest (`derivation`) | `AIAST` + `HRESCH` | `CREATE` |

`occurredPeriod` holds the run's start and end. `recorded` holds the time the manifest was written. Human involvement is recorded as `agent:Humanagent` with a `Practitioner` (a synthetic "researcher" persona), only when a human actually triggered or reviewed the run. Otherwise it is omitted, and the manifest says `human_involvement: none`.

## 6. Research outputs

| Output kind | Resource | Key elements |
|---|---|---|
| Observed source-data statistic | Observation, `status: final` | **AIAST** (Phase 6 IG review). The IG requires the label on every resource "influenced by AI in any way", and an AI-derived pattern chose the test. A `note` says the value is computed without AI. `performer` → the non-AI engine Device (alternate-reference). `subject` → Group (synthetic cohort). `method.text` describes the statistical method. `category.text` "source-data statistic (computed without AI; test selected by AI)". |
| AI-derived finding (e.g. cluster structure in embedding space) | Observation, `status: preliminary` | AIAST. `category.text` "AI-derived finding". `device` → foundation model Device (use case 3: `Observation?device=`). `performer` → the analysis-models AI-Device through the `alternate-reference` extension, as in the IG's `Observation-glasgow` example (G-25). **`AIconfidence` extension** (IG 1.0.0), `valueRange` = the 95% CI of the result. `extension:workflow-researchStudy` → ResearchStudy. |
| Statistical association (embedding-derived vs. baseline) | Observation, `status: preliminary` | AIAST. `component`s for effect size, CI bounds, p-value and n. `note` for confounders and multiple testing. |
| Research hypothesis | Observation, `status: preliminary` **[interpretation]** | AIAST. `performer` → analysis-models AI-Device (alternate-reference). No AIconfidence: a hypothesis statement has no confidence value, and inventing a certainty rating would overstate it. `category.text` "candidate research hypothesis (exploratory, not validated)". `valueString` for the natural-language statement. The full evidence record is in the analysis manifest. R4 has no Hypothesis resource (G-09). |
| Synthetic prediction (optional) | RiskAssessment, `status: preliminary` | AIAST. `subject` → Group. `method.text` "linear probe on life2vec embeddings". `prediction.probabilityDecimal`, `basis` → evidence Observations. Used only when the target is health-related. |
| Research context | ResearchStudy | `status: active`, `objective`s = the research questions. `HTEST`. This is **not** an AI Transparency profile. |

**As implemented (Phase 4):** see `provenance/lineage.py::_analysis_resources` and `docs/hypothesis-engine.md`. Every row above is produced except "Research hypothesis" with structured variables (G-09). The RiskAssessment summarises the top quintile of an embedding-based predictor for the outcome with the best AUC, with `performer` set to the analysis-models AI-Device (the logistic probe made the prediction; the foundation model supplied the features).

A synthetic cohort is a `Group` (`type: person`, `actual: false`, `quantity`). No Patient resources are created for individual synthetic persons, for data minimisation (G-11).

## 7. Bundles

* **Transaction bundle** for persistence to HAPI (the IG's recommended pattern), with `urn:uuid:` fullUrls resolved by the server.
* **Collection bundle** for export, with server-assigned `fullUrl`s so every reference resolves inside the bundle. References to external documents (e.g. the upstream GitHub repo) appear only as `url` in `DocumentReference.content.attachment` or in `relatesTo` text. They are listed in the bundle's companion `references.json` as explicitly external.
* Validation runs on the collection bundle, so the profile discriminators (`who.resolve()`) can resolve.

## 8. Relationships kept outside FHIR (manifest only)

| Relationship | Why not FHIR |
|---|---|
| Train/val/test person membership | No suitable element. Also data minimisation. |
| Checkpoint SHA-256 as integrity hash | `Attachment.hash` is SHA-1 by definition (G-04). |
| Software dependency lock (all packages) | Too large and not semantically typed. Referenced as an attachment of the manifest. |
| Tokenisation function (variable → token rules) | No R4 representation for a transformation specification beyond free text or StructureMap. StructureMap is not appropriate here (G-07). |
| Model-to-model lineage (fine-tuned from / checkpoint of) | No standard relation between Devices for model lineage (G-03). `Device.parent` describes physical composition and is **not** used. |

## 9. As implemented (Phase 2)

Code:
* `adapters/fhir/terminology.py`: every URL and code
* `adapters/fhir/resources.py`: builders
* `provenance/lineage.py`: manifests → resources
* `adapters/fhir/bundle.py`: bundles

Example output: `fhir/examples/demo-bundle.json`, which has 18 resources.

| Role | Resource | Profile | AIAST |
|---|---|---|---|
| Research context | ResearchStudy | – | no |
| Synthetic cohort | Group (`actual: false`) | – | no |
| Generator software, pipeline software | Device ×2 (`type.text` "Software (non-AI pipeline component)") | – | no |
| Dataset documentation | DocumentReference | – | no |
| Preprocessing / tokenisation specification | DocumentReference | – | no |
| Execution manifests (data generation, preprocessing, training, evaluation, inference) | DocumentReference ×5. The attachment holds the exact immutable manifest bytes, and the identifier holds their SHA-256. | – | no |
| Model card | DocumentReference | AI-ModelCard | no |
| Model version | Device | AI-Device | no |
| Person embeddings (summary; vectors stay outside FHIR) | DocumentReference | L2VF-AI-Output-DocumentReference (**experimental, not HL7**, see `docs/experimental-profiles.md`) | **yes** |
| Source-data, preprocessing and training provenance | Provenance ×3 | – (base) | no |
| Inference provenance | Provenance | AI-Provenance | no (its target carries it) |

AIKind codes used on the AI-Device:
* `Foundation-Models`
* `Deterministic-AI`: verified bit-identical repeated inference on one platform; see the model card caveat
* `Population-Health-and-Operations`
* `AI-for-Structured-Clinical-Data`: its `text` notes the non-health data (G-02)

Validation command, run in `eclipse-temurin@sha256:29a2…` with validator 7.0.7:

```
-version 4.0.1 -ig hl7.fhir.uv.aitransparency#1.0.0 -tx n/a -allow-example-urls true
```

* `-tx n/a`: nothing is sent to a terminology server. Codes are checked against the loaded packages, and MIME types are reported as "not validated".
* `-allow-example-urls true`: needed because the confirmed identifier namespace is `example.org`, which the validator otherwise reports as an **error**.
* The validator still tries to fetch unknown canonical URLs, such as a mistyped profile, from hl7.org. Package downloads also need network access on the first run.
