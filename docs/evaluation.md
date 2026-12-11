# Phase 6: scientific evaluation

Status: Phase 6, 2026-12-11. All numbers below come from `make evaluation` run on the `make demo` lineage (1,000 synthetic persons, seed 42). The raw results are in `docs/results/evaluation-*.json`. The code is in `evaluation/`, and its methods are tested in `tests/test_evaluation.py`.

**Revised after a review against the IG's narrative pages** (requirements, guidance, use cases, futures and examples on hl7.org, 1.0.0 STU1). That review changed the mapping in five places and added two gaps; see §0.

Everything here is about a **synthetic** dataset and a toy-scale model. The results describe what the FHIR representation and the tooling can and cannot carry. They say nothing about life2vec's scientific validity or about any real population.

**Scope of claims.** The findings below are the provenance, reproducibility, interoperability and governance measurements; they test the standard and the tooling, which behave the same on simulated and real data. Model metrics that appear (AUC, accuracy) are used only to show that outputs are produced and traceable, never as evidence about model quality.

## 0. Alignment with the IG's narrative (review)
The first version of this evaluation followed the package's StructureDefinitions and missed normative text and patterns that only the IG's pages carry:

| IG text or example | Before | Now |
|---|---|---|
| "every AI-influenced Resource **SHALL** be labeled"; Creator SHALL label, Consumer SHALL recognise (requirements page) | G-22 said the IG does not require the label | The IG requires it; what is missing is a profile that enforces it. The experimental profiles enforce the IG's own rule. |
| "influenced by AI **in any way** SHALL carry" the label; recorded Provenance "SHALL conform to the AI Provenance profile" | Source statistics whose test an AI chose were unlabelled, with base Provenance | AIAST, plus an AI-Provenance where the AI systems are `informant` and a non-AI engine is `performer` (G-24) |
| AI is "any computer-based logic that touches health data in a way that might impact the confidence in the data downstream"; the `Machine-Learning-Models` code | k-means and logistic probes modelled as a non-AI `assembler` | Their own AI-Device and a second AI agent (G-10) |
| `Observation-glasgow` example: AI as `performer` through `alternate-reference` | `Observation.device` only, with 24 validator warnings | `performer` via alternate-reference, plus `device` (G-25 resolved; 0 such warnings) |
| AI Confidence extension (active in 1.0.0) | Not used | `valueRange` = 95% CI on the AI-derived findings |
| Discovery queries: `Provenance?target=…&reason=AIAST`; use case 3 `Provenance?agent=Device/…`, `Observation?device=…` | Not tested | Tested on HAPI. The `reason` query fails with 400, because the parameter does not exist in R4 or the IG (G-29). The use-case-3 queries find everything. |
| Observability factor "Oversight" (human review); Input-Prompt SHOULD | Not discussed | G-30: FHIR cannot state that *no* human reviewed. An encoder has no prompt; its inputs are `Provenance.entity`, which the IG allows. |

The G-26 identity rule is consistent with the IG. Use case 3 needs exactly one Device per model, and the IG's Device examples carry no `manufactureDate`.

## 0b. Conformance to the IG's narrative requirements
The HL7 validator checks the profiles, but most of the IG's obligations are prose on its requirements page. `evaluation/ig_requirements.py` (`python -m evaluation ig`) turns each normative statement into a check, citing the text and its level.

Which resources are AI-influenced comes from the lineage, not from the labels, so the label check is not circular. A test removes a label and sees LABEL and PROV-TARGET fail.

| Check | Level | Registry export (49 resources) | Synthea export (441) |
|---|---|---|---|
| LABEL: every AI-influenced resource carries AIAST | SHALL | 26/26 | 211/211 |
| LABEL-SCOPE: no label outside the AI-influenced set | consistency | 0 extra | 0 extra |
| NO-TAG: label, not tag | guidance | pass | pass |
| PROV-PROFILE: Provenance of AI-influenced resources is AI-Provenance | SHALL | 7/7 | 215/215 |
| PROV-TARGET: AI-Provenance targets labelled | SHALL | pass | pass |
| DEVICE-TYPE: Device.type Artificial-Intelligence | MUST | 2/2 | 2/2 |
| AI-AGENT, MODELCARD-ROLE (profile requirements stated in the narrative) | SHALL | pass | pass |
| INPUTS: inputs captured as Provenance.entity | SHOULD | 3/3 | 211/211 |
| DEVICE-MS: AI-Device Must Support elements | MS | populated where applicable | same |
| INLINE, CONSUMER, SENSITIVE | MAY / SHALL NOT / SHOULD | informational or by inspection | same |

**Changes the recheck led to:**
* `contact` added on the AI-Devices.
* `identifier` and `modelNumber` added on the AI component Devices.
* `url`, `safety` and `owner` are left empty, with reasons: they describe networked or physical medical devices.

**New gap G-32.** R4 requires a profile that sets Must Support to "make clear exactly what kind of 'support' is required", and the IG never does.

## 1. Provenance completeness

**Question.** Starting from an AI output and following only FHIR references, how much of the producing run's execution manifest (spec §7) can a consumer reach, and in what form?

**Method** (`evaluation/completeness.py`):
* The ground truth is the manifest of the run that produced the output (inference for the embeddings, analysis for the other outputs). Each of the 23 spec §7 fields is flattened to its leaf values.
* The resources reachable from the output through FHIR references are collected with `trace_back`, which follows FHIR edges only. Manifest-only edges are excluded.
* Each value is looked up in those resources and classified by the best place it was found:

| Level | Meaning |
|---|---|
| structured | The exact value is in a non-narrative element whose meaning HL7 defines (e.g. `Provenance.occurredPeriod.start`, `Device.deviceName.name`) |
| convention | The exact value is in a structured element, but its meaning comes only from a project-local identifier system (`http://example.org/...`) or a free-text label (`Device.version.type.text`) |
| free-text | Only in narrative, `description`, `note` and similar elements |
| attachment | Only inside a base64 attachment (manifest JSON, model card) of a resource on the trace |
| absent | Not reachable through FHIR |

* Matching is conservative:
  * Strings of at least 8 characters match by equality, or as a substring of free text.
  * Shorter strings, numbers and booleans count only under the same key.
  * Terminology codes are never matched.
  * Two false positives found while building the method were removed and are now covered by tests: `"1.0.0"` matching an unrelated software version, and `"performer"` matching a participant-type code.
* **Limitation.** A match shows that a value is *reachable*, not that the element describes that run. For example, a git commit shared by two runs matches either one.
* A field's level is the level of its *least* reachable value.

**Results.** The 26 AI-influenced outputs are:
* 1 embeddings DocumentReference;
* 6 AI-derived findings;
* 9 candidate hypotheses;
* 1 RiskAssessment;
* 9 source-data statistics. These are AI-influenced only because an AI chose the test; for them the inference steps of the chain do not apply, and the evaluation marks those steps "not applicable".

Results are identical for the exported bundle and the copy read back from HAPI, and identical within each output category.

| | Embeddings | AI-derived analysis outputs (16) |
|---|---|---|
| Spec §9 chain fully reachable through FHIR references (applicable steps) | 26/26 outputs | |
| §7 fields at *structured* level | 4 / 23 | 4 / 23 |
| … at *convention* level | 5 | 4 |
| … free-text only | 1 (dataset identifier) | 1 |
| … attachment only | 12 | 14 |
| … absent | 0 | 0 |
| … not recorded by the run | 1 (evaluation metrics) | 0 |
| Share of all §7 *values* at structured / convention / free-text / attachment | 4.0 % / 6.3 % / 1.6 % / 88.1 % | 3.6 % / 5.7 % / 1.4 % / 89.3 % |

The source-data statistics have the same field levels as the other analysis outputs. Their value shares are 3.6 / 4.3 / 1.4 / 90.7 %.

Where each field lands (analysis outputs):
* **Structured (HL7 semantics):**
  * execution start and end (`Provenance.occurredPeriod`, `DocumentReference.date`);
  * model identifier and model version (`Device.deviceName`).
* **Convention:**
  * run identifier (DocumentReference identifier under a project system);
  * checkpoint and dataset checksums (SHA-256 identifiers, G-04);
  * git commits: the upstream commit is on the AI-Device (`Device.version` with a text label). The wrapper commit is on the pipeline software Device, which is structured.
* **Free text:** dataset identifier (`DocumentReference.description`). The Group identifier is not on the derivation trace, because `subject` is context, not derivation.
* **Attachment only:**
  * dataset version, preprocessing version and token vocabulary;
  * input and output references, and output checksums;
  * task definition, model parameters and random seed;
  * software dependencies (73 values) and execution environment;
  * evaluation metrics, human involvement and known limitations.

Upstream runs, measured from the same outputs (fields at structured / convention / free-text / attachment / not recorded):

| Run | Structured | Convention | Free-text | Attachment | Not recorded |
|---|---|---|---|---|---|
| training | 4 | 5 | 1 | 13 | 0 |
| evaluation | 3 | 5 | 1 | 12 | 2 |
| preprocessing | 2 | 5 | 1 | 10 | 5 |
| data generation | 2 | 3 | 1 | 10 | 7 |

For training, 5 of the 38 parameter values reach FHIR elements: `n_encoders`, `hidden_size`, `n_heads`, `max_length` and `vocab_size`, as labelled `Device.property` entries. The other 33 are in the attachment.

A negative test (`test_completeness_detects_a_broken_chain`) shows the measure is sensitive:
* Removing the training Provenance breaks exactly that step for model outputs. For the source statistics it also cuts preprocessing, which they reach only through training.
* The training manifest stays reachable through a second path, the model-card Provenance, and the step breaks only once that is also removed.

**Interpretation.**
* The *chain* from an output to its data is fully navigable with FHIR references (RQ2).
* Most of the *content* a reviewer needs to reproduce or assess the output travels only as opaque attachment bytes: parameters, seed, environment, dependencies, metrics and limitations. That makes it auditable by this project's tools (L2 re-hashes and parses the manifests) but not by a generic FHIR consumer. AI Transparency on FHIR 1.0.0 names the model, the time and the inputs. It has no elements for how the run was configured (G-05, G-13, G-07).

## 2. Reproducibility

**Method** (`evaluation/reproducibility.py`):
* The whole workflow (data → train → evaluate → embed → hypotheses → export) runs twice from empty workspaces with the same seeds and the same commands as `make demo`.
* The two replicates are compared file by file (SHA-256, recorded in the manifest and re-hashed on disk), manifest field by field, and FHIR resource by resource.

**Results** (34–37 s per replicate on macOS arm64, CPU):

| Artefact | Identical? |
|---|---|
| Dataset (6 tables and the dataset checksum) | yes |
| Vocabulary (preprocessing and training) | yes |
| Model checkpoint `model.pt` | yes (SHA-256 `5aa23fb5…`, also identical to the earlier demo run) |
| Embeddings `embeddings.npz` | yes (`f06fac1e…`) |
| Evaluation metrics; analysis metrics | yes |
| `evidence.json` | yes |
| `hypotheses.json` | **no**. Of 918 values, only `analysis_run_id` differs: all statistics, statements, flags and model versions are identical. |

The manifests differ only in execution identity (run id, start and end, output directory and training seconds). Since the G-26 fix, preprocessing run ids are per execution too.

**FHIR export (after the G-26 fix).**
* Each replicate exports 49 resources.
* 41 have run-scoped ids, so each execution adds its own records.
* The 8 resources with the same id in both exports are **all identical**: the foundation-model AI-Device, the analysis-models AI-Device, the model card, the 3 software Devices, the Group and the ResearchStudy.
* Publishing the second replicate therefore changes nothing that the first replicate's Provenance points at. HAPI treats an identical `PUT` as a no-op: no new version (`tests/test_hapi.py::test_republishing_is_idempotent`).
* This is tested end to end by `test_reproduction_never_rewrites_a_shared_resource`, which runs two complete tiny replicates.

**Before the fix**, 7 of the 12 shared resources differed:
* the AI-Device, the model card, the dataset, preprocessing and embeddings DocumentReferences, the preprocessing manifest and the preprocessing Provenance;
* they were keyed by content (checkpoint hash, dataset checksum, embeddings hash, a content-derived preprocessing run id) but carried run facts: `manufactureDate`, the model card's links to "its" run manifests, `occurredPeriod`, run-id identifiers, and the wrapper commit;
* every transaction entry is a `PUT`, so the second publish replaced the first's version, and the first run's version-independent Provenance then pointed at a resource describing the second run.

**How it was fixed (G-26).**
* The standard remedy, version-specific `Provenance.target` as R4 recommends, could not be used. HAPI 9.0.0 as configured here **silently strips the version** from every reference it stores, both explicit `…/_history/1` references and with `auto_version_reference_at_paths` enabled, and still answers 201 (probed on throwaway resources, then reverted).
* The fix is an identity rule that works on any server. A content-keyed resource holds only content facts:
  * the AI-Device drops `manufactureDate` (Must Support in AI-Device) and the wrapper commit;
  * the model card drops run ids, dates and run links, and a new run-scoped Provenance links it to its training and evaluation runs.
* Resources that describe an execution are keyed by that execution:
  * the dataset DocumentReference by its data-generation run, and the embeddings DocumentReference by its inference run;
  * the preprocessing run id is created once per preprocessing cache instead of being derived from content.
* Completeness is unchanged: the same 4 / 4–5 / 1 / 12–14 field split, and every chain complete.

**Defect found and fixed.**
* Before Phase 6, the model *version* was derived from the training run id, while the Device *id* came from the checkpoint hash.
* Two trainings producing identical bytes therefore gave the same Device two versions.
* The version is now `{name}-{checkpoint_sha256[:8]}` (`adapters/life2vec/pipeline.py`, test `test_model_version_is_content_derived`).

**Scope.**
* Bit-identical results are shown on one platform (macOS arm64, CPU, the pinned packages).
* Cross-platform reproducibility was not tested and is not claimed.

## 3. Interoperability

**Method** (`evaluation/interoperability.py`):
* The official HL7 validator 7.0.7 with `hl7.fhir.uv.aitransparency#1.0.0` (and the experimental project package) runs on the export and, separately, on the copy read back from HAPI 9.0.0.
* Each resource is compared after the round trip, ignoring `meta.versionId`, `lastUpdated`, `source` and the order of security labels.
* Searches are run that any FHIR client could issue without this project's code, including the IG's own discovery queries.

| Check | Result |
|---|---|
| L1 on the export: validator executed / errors / warnings | yes / **0** / 132 |
| L1 on the HAPI copy | yes / **0** / 132, the same issue groups |
| L1 warning groups | 129 × "unable to validate code … without terminology services" (all UCUM, `http://unitsofmeasure.org`, including the 12 confidence-interval bounds); 3 × AIAST not in PurposeOfUse (G-16). The 24 "all observations should have a performer" warnings are gone since the IG's alternate-reference pattern was adopted (G-25). |
| Project gate (escalated `ai-*` and unknown-profile warnings) | pass |
| Round trip | 49/49 resources identical after normalisation |
| IG discovery query `Provenance?target=<output>&reason=AIAST` (requirements page) | **HTTP 400**: "Unknown search parameter reason". Neither R4 core nor the IG defines it (G-29). |
| `Provenance?target=<output>&agent-role=AIdeviceTypeCS\|Artificial-Intelligence` | an AI-Provenance for 26/26 outputs |
| IG use case 3: `Provenance?agent=Device/<model>`; `Observation?device=Device/<model>` | 3/3 AI-Provenances and 15/15 Observations of this export found |
| `_security=v3-ObservationValue\|AIAST` | finds all 26 AI-influenced outputs, and no other resource of this export |
| `Device?identifier=<sha256 system>\|<checkpoint>` | exactly the exported AI-Device |
| HAPI `$validate` on the stored, unmodified inference AI-Provenance | **422**: "Slice `Provenance.agent:AIagent` … required, but not found". The same resource passed HAPI's request validation when it was written in the transaction. See **G-27**. |

**Limit of the L1 evidence.**
* The validator runs with `-tx n/a` (no terminology server, by design, AD-16).
* All 129 such warnings concern UCUM units (the dimensionless unit `1` on every ratio). Those units are therefore not checked.
* The HL7 and THO codes (AIAST, HTEST, AIdeviceTypeCS and others) produced no such warning. Their code systems are in the loaded packages. Whether every one of those codes was checked for existence was not tested separately.
* "0 errors" therefore covers structure, profiles and the packaged code systems, but not UCUM.

## 3b. Comparison with a provenance standard outside FHIR: Workflow Run RO-Crate

**Why.** "About 89% of §7 values reach FHIR only as attachments" needs a reference point: is that a limit of FHIR, or of describing ML runs in any standard?

**Method** (`evaluation/rocrate.py`, `python -m evaluation rocrate`):
* The **same execution manifests** (registry lineage of `make demo`, inference run `89725723…`) are exported as an RO-Crate 1.3 conforming to **Process Run Crate 0.6**: one `CreateAction` per run, linked through `object` and `result`.
* The two richer Workflow Run profiles need a workflow definition, which this pipeline does not have.
* **Mapping rule, as for FHIR:** use every defined term that fits (RO-Crate 1.3 context, schema.org, the profile); otherwise a `PropertyValue` (name/value, which the profile allows for values that are not files); otherwise only the attached manifest. AI outputs carry `digitalSourceType` (IPTC trained-algorithmic-media values), the counterpart of AIAST.
* **Validated** with roc-validator 0.14.0 (pinned).
  * **Valid at REQUIRED level.**
  * At RECOMMENDED level 5 items are unmet:
    * local ids for Python and for code run from a dirty worktree;
    * no publisher (none was invented);
    * recommended properties on data and licence entities;
    * `endTime` values with microseconds. ISO 8601 allows decimal fractions, so this is a validator strictness quirk; the timestamps were kept, so they match the manifests exactly.
* **Measured** with the same 23 fields, levels and matching rules as §1. Two rules were added for both standards:
  * a pinned requirement `name==version` counts when a software entity carries that name and version;
  * a short value counts in a property named like the manifest key.

  The FHIR result was re-measured with these rules on the same lineage, and is unchanged. **Both rules were added after seeing the first results.** They help RO-Crate, where the information is present but stored differently from the manifest; this is not a pre-specified method.

**Results** (fields of the producing run; same lineage, same records):

| | FHIR export | Process Run Crate |
|---|---|---|
| Inference: fields structured / convention / free-text / attachment / not recorded | 4 / 5 / 1 / 12 / 1 | **10** / 6 / 1 / 5 / 1 |
| Analysis | 4 / 4 / 1 / 14 / 0 | **11** / 6 / 1 / 5 / 0 |
| Inference: **values** structured / convention / free-text / attachment | 3.3 / 5.3 / 1.3 / **90.1 %** | **80.3** / 10.5 / 0.7 / **8.6 %** |
| Analysis (hypotheses) | 3.0 / 4.8 / 1.2 / **91.0 %** | **74.7** / 14.5 / 0.6 / **10.2 %** |

The value shares are dominated by the dependency pins (about 90 packages). RO-Crate types them (`softwareRequirements`); FHIR has no element for them, although each could be modelled as a separate Device, clumsily. The field counts are the fairer summary: **4 against 10–11 structured fields**.

**Why each field differs** (annotated in the code; no difference is left unexplained, which a test checks):
* **Standard, robust** (4 fields reach *structured* in RO-Crate and cannot in R4). Checked against the pinned R4 package:
  * run identifier: R4 Provenance has no `identifier`; an action has `identifier`;
  * checkpoint and output checksums: R4 `Attachment.hash` is SHA-1 only (G-04); RO-Crate `File` is `schema:MediaObject` with `sha256`;
  * dataset version: R4 DocumentReference has no `version` (G-06); `schema:Dataset` has one.
* **Standard, but with a FHIR workaround** (5 fields reach *convention* in RO-Crate): model parameters, random seed, evaluation metrics, preprocessing and vocabulary details. R4 has no base element for name/value parameters of an activity (G-05), and the profile has `PropertyValue`. However, **FHIR custom extensions** would reach the same convention level. This project avoided custom extensions on principle, so this part of the gap is partly a choice.
* **Mapping**, i.e. this project's FHIR export could do better (3 fields):
  * git commit: recorded once, on the training run's pipeline Device;
  * dataset identifier: on the Group, which is context rather than on the derivation trace;
  * task definition: Provenance.activity.text holds a shorter text.
  * Fixed, these would reach convention or free-text level, not structured.
* **Mixed** (1): input references.

**What neither carries:**
* the execution environment (operating system, machine, thread settings): RO-Crate's `environment` is for environment variables only;
* human involvement, including "no human involved" (G-30 has a counterpart in RO-Crate);
* known limitations;
* aggregate values such as the hash of the dependency list.

**What only FHIR does here:**
* AI involvement as a **mandated, searchable label** (AIAST, `_security`) with AI agent roles and model-card linkage. RO-Crate's `digitalSourceType` is a media-provenance marker (IPTC digital source types; whether schema.org lists it as pending was not verified) with no mandate.
* **Per-resource granularity:** each hypothesis or patient prediction is a resource; in the crate, outputs are files.
* **Clinical subjects and server-side discovery:** use cases 3 and 4 on HAPI.
* Validation against IG profiles.
* The upstream evaluation run is reachable from FHIR outputs through the model card's Provenance. In the crate it is not on the trace, because nothing derived from it.

**Interpretation.**
* The opacity found in §1 is largely a property of FHIR R4 and the IG, not of describing ML runs in general.
* The two are complementary. RO-Crate types *how a run was done*. FHIR labels *what is AI-generated* within health data infrastructure, and makes it findable.
* **A concrete proposal (untested):** attach the execution record to the FHIR DocumentReference as a **Process Run Crate** (`application/ld+json`, profile `https://w3id.org/ro/wfrun/process/0.6`) instead of project-specific JSON. FHIR would still see an attachment, but its content would follow a published standard with a validator. This helps G-05 and G-13 without new FHIR extensions. It does **not** solve G-07: RO-Crate has no terms for tokenisation either, only name/value pairs.
* **Limits:** one lineage; the simplest of the three Workflow Run profiles; the 23 fields come from this project's own spec; and both mappings and the classifier are this project's work. An independent second mapping would be needed for a publishable comparison.

## 4. Semantic adequacy: institutional responsibility, access restrictions and authorisation (G-12)

**Method** (`evaluation/governance.py`):
* Variants of the demo resources add one governance requirement each, using only base R4 elements and codes from the pinned packages.
* Each variant is validated by the HL7 validator (in context, within the full bundle) and by HAPI `$validate` (nothing is stored).
* A control re-validates the unmodified resources, so pre-existing issues are not blamed on a variant.
* The custodian organisation and the authorisation are **placeholders**, not real bodies or approvals.

| Requirement | Representation tried | L1 | HAPI `$validate` | Assessment |
|---|---|---|---|---|
| (control) | unmodified ResearchStudy, embeddings DocumentReference and AI-Provenance | 0 errors; the known G-16 warning | AI-Provenance 422 (G-27) | baseline |
| Legally responsible organisation | `ResearchStudy.sponsor` → Organization ("legally responsible for the study") | 0 issues | 200 | adequate for the study. It does not say who is responsible for the *model* or the *output*. |
| Responsibility for an AI output | `Provenance.agent.onBehalfOf` → Organization, plus `Provenance.policy` (URI) | 0 new issues | only the control's G-27 error | partial. `provenance-participant-type` has `custodian` (keeps a true copy) but no "legally responsible", "data controller" or "data processor" role. The policy is an opaque URI. |
| Access restriction | `meta.security` R (restricted) + RESCOMPT (research project compartment) + NOREUSE + NORDSCLCD | 0 issues | 200 | partial. RESCOMPT and NOREUSE fit project-bound research use. NORDSCLCD is defined against a *patient consent directive*, which registry research does not have. No code says "aggregated results only may leave" or gives a minimum cell size. Labels state policy; enforcement is up to the server (G-22, G-23). |
| Basis for the label | DS4P 1.0.0 (draft) `sec-label-basis`, `sec-label-classifier`, `sec-label-related-artifact` on the R label | 0 issues | 200 | partial. The mechanism exists and validates. The basis has no usable code (G-28), and `RelatedArtifact` cannot reference a Contract (only a URL). |
| Regulatory authorisation | `Contract` (status executed, applies, authority, subject = ResearchStudy) referenced as a `Provenance.entity` | 0 errors, after adding `term.offer` (1..1 in R4) | Contract 200 | partial. Representable, but Contract models offers between parties. An authorisation needs an artificial `term.offer` and has no element for legal basis or approving authority type. R4 `Consent` was examined and **not used**: it is defined as "a healthcare consumer's choices", and registry research is not consent-based. |

**Terminology finding.**
* In THO 7.5.0, `_ActGDPRPrivacyLaw` has a single child, `GDPRCONSENT`.
* None of the other lawful bases for processing has a code, for example public-interest tasks or scientific research with safeguards. The legal basis for registry-based research therefore cannot be coded with the pinned terminology. See **G-28**.

**Output-control screen.**
* None of the 33 count components (sample sizes, event counts, cluster sizes, positive cases) in the demo export is below 3.
* That is a property of this synthetic n = 1,000 demo, not a guarantee. Smaller cohorts would trip it.
* Per-person outputs (the embeddings) are micro-data and could not leave a protected environment at all. See `docs/security.md`.

## 5. Answers to the research questions

* **RQ1, representation.**
  * The IG can represent *that* an output was produced by a named model version, when, from which inputs, under which study, and that it is AI-asserted.
  * All of these validate against 1.0.0, survive a server round trip, and can be queried with standard searches. The IG's model-discovery queries (use case 3) work; its `reason` query does not (G-29).
  * It represents a *population foundation model* only through the generic `Foundation-Models` code (G-01), and non-health registry inputs not at all (G-02).
* **RQ2, traceability.**
  * Yes, for navigation: 26/26 AI-influenced outputs reach every applicable step of the §9 chain through FHIR references.
  * No, for content: about 89 % of the §7 values reach a generic FHIR client only as attachment bytes.
  * Across *re-executions*, traceability needed an identity rule (G-26). Version-specific references, the standard remedy, did not survive HAPI 9.0.0.
* **RQ3, shortfalls with non-health data.** Covered by G-02 (no data-domain code, HTEST defined for *health* data), G-07 (no element for the tokenisation that turns registry tables into events), and G-28 (no legal-basis codes for registry research).
* **RQ4, standards as accountability mechanism.**
  * Partly. The standard gives stable, queryable hooks: AIAST, Provenance, identifiers and `_security`.
  * Its central obligation exists: every AI-influenced resource SHALL be labelled, and consumers SHALL NOT read missing Provenance as "no AI".
  * But tools cannot check that obligation, and other rules are weak:
    * the label requirement is narrative, so only a profile the producer chooses to claim enforces it (G-22);
    * `ai-target-aiast` is a warning (G-14);
    * an unresolved target passes vacuously (G-15);
    * the same resource gets different verdicts from different tools and from different operations of the same server (G-21, G-27);
    * whether *no* human reviewed an output cannot be stated (G-30).
  * In this prototype, accountability rests on the combination of IG, experimental profile, L2 rules and immutable manifests, not on FHIR conformance alone.
* **RQ5, what is needed to reproduce and assess model-generated knowledge.**
  * Reproduction needed everything in the §7 manifest: seed, parameters, pinned dependencies, platform, and code and upstream commits.
  * It produced bit-identical models, embeddings and evidence on one platform.
  * Critical assessment also needed things §7 does not list but this project records:
    * a comparison against simple baselines; without it, a toy model's AUC could be mistaken for a signal;
    * a direct source-data test next to each model-derived pattern (in the demo it did not support H-02, a pattern the embeddings suggested);
    * multiple-testing correction, known confounders and synthetic ground truth.
  * None of these has a typed home in R4 (G-09). Today they are reachable only as Observation components, notes and attachments.

## 6. Threats to validity
* **Model metrics carry no external meaning.** The data are simulated, so any signal is one the simulator created. The model and samples are too small to separate the embeddings from baselines. A method-validation study (planted effects of known size, varied population size) would be needed before the model side could support claims about the method.
* One synthetic dataset, one model size, one platform. The reproducibility result does not generalise beyond them.
* Completeness classifies *where* a value is found, not whether a consumer would interpret it correctly. The levels are this project's own scale.
* The first version of this evaluation was built from the IG's StructureDefinitions and missed normative narrative (§0). It was revised after the narrative pages were read, which shows how much of the IG's meaning lives outside its computable artefacts.
* The gap analysis is written by the same team that built the mapping. A different mapping (e.g. more `Device.property` entries) would move some fields from attachment to convention. It would not change the structured count, which is set by what R4 and the IG define.
* L1 runs without terminology services (§3).
* The governance variants use placeholders. Whether a real authorisation fits `Contract` depends on its actual content, which this project does not have and did not seek.
