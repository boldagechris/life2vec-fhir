# FHIR interoperability gap analysis

Status: G-01 to G-13 were seeded in Phase 0 from reading the specification. **G-14 to G-18 were observed by running the validator in Phase 2.** Each entry must be confirmed or refuted against generated, validated resources in Phase 6. Any proposed extension is experimental and is **not** an HL7 artifact.

Column key:
* **Adequacy**: `adequate` / `partial` / `inadequate`
* **Ext?**: would a new extension be required?

| ID | Information requirement | Existing FHIR representation | Profile / extension | Adequacy | Limitation | Proposed solution | Ext? |
|---|---|---|---|---|---|---|---|
| G-01 | Population foundation model as a model class | `Device.extension:aiKind` = `Foundation-Models` | AI-Device / AIKind | partial | The codes under `Foundation-Models` are LLM, vision and vision-language only. There is no code for sequence or event-based foundation models over registry data. | Use the parent `Foundation-Models`, plus text. Propose a child code to THO. | no (terminology change) |
| G-02 | Non-healthcare registry data (labour, education, income, residence) | `AI-By-DataType` codes; `HTEST` label | AIKind, DS4P | inadequate | Every data-type code is medical. HTEST is defined for *health* test data. | Text, plus a manifest. Propose a data-domain code or extension. | likely |
| G-03 | Model training lineage (dataset → model) | base `Provenance` with target = Device | none in IG | partial | The IG covers AI *output* provenance only. There is no activity code for training, and no relation for fine-tuned-from. | Base Provenance with text-only activity. Propose an activity code. | possibly |
| G-04 | Checkpoint / dataset integrity hash | `Attachment.hash` (SHA-1), `Identifier` | – | inadequate | R4 has only SHA-1. No algorithm field. | `urn:sha256:` identifier and the manifest. | possibly |
| G-05 | Architecture and hyperparameters | `Device.property`, `Device.version` | AI-Device | partial | No coded property types. Values are numeric or code only. | `type.text` + the model card | no |
| G-06 | Dataset / manifest document types | `DocumentReference.type` | none | partial | There are no codes for "dataset documentation" or "AI execution manifest". | `type.text` | no (terminology) |
| G-07 | Tokenisation and semantic transformation | – | – | inadequate | No resource for ML preprocessing specifications. | DocumentReference wrapping a JSON spec | TBD |
| G-08 | Embedding provenance (vector outputs) | DocumentReference + AI-Provenance | AI-Provenance | partial | Not clinical data. AIAST applies, but no element describes the embedding space. | DocumentReference + manifest | TBD |
| G-09 | Research hypotheses with statistical evidence | Observation (R4). Evidence / ArtifactAssessment are R5 only. | none | partial | R4 has no hypothesis or evidence resource. | Observation `preliminary` + components | TBD |
| G-10 | Cascaded models (embedding model → probe / clustering) | Multiple Provenance | AI-Provenance | partial | Listed as out of scope in IG `future.md`. | Chained Provenance via entity | TBD |
| G-11 | Population-level subject of AI outputs | `Group` | – | partial | Some outputs refer to embedding-space clusters, not defined cohorts. | Group with `characteristic` text | no |
| G-12 | Institutional responsibilities, access restrictions, regulatory authorisations | `Provenance.agent.onBehalfOf`, `Consent`, `Contract`, DS4P labels | DS4P | TBD | To be investigated in Phase 6 | – | – |
| G-14 | AI-Provenance targets **must** carry AIAST | Invariant `ai-target-aiast` | AI-Provenance | partial | The invariant is defined with `severity: warning`, although its text says "shall". A resource with no AIAST label therefore still *conforms*. Verified by validator 7.0.7 (`tests/test_fhir_validation.py::missing_aiast`). | Project gate escalates the warning. Propose `severity: error` to HL7. | no |
| G-15 | Rejecting AI outputs whose target cannot be resolved | `ai-target-aiast` uses `resolve().empty() or …` | AI-Provenance | inadequate | The invariant passes **vacuously** when a target cannot be resolved, so a Provenance pointing at nothing conforms (verified: 0 errors, 0 warnings). | L2 rule L2-REF / L2-AIAST-TARGET | no |
| G-16 | AIAST as the Provenance reason | `Provenance.reason` (extensible binding to v3 PurposeOfUse) | AI-Provenance `reason:AIReason` | partial | The IG **requires** `v3-ObservationValue#AIAST` in `reason`, but AIAST is not in PurposeOfUse, so every IG-conformant AI-Provenance gets a binding warning. This is an internal tension between the IG and the core binding. | Accept the warning and document it | no |
| G-17 | Wrong or misspelled profile URL | `meta.profile` | – | partial | The validator reports an unknown profile as a **warning** ("has not been checked because it could not be found"), so a resource claiming a non-existent AI profile still conforms. | Project gate escalates it. L2-PROFILE whitelist. | no |
| G-18 | Integrity of documentation attachments | `Attachment.hash` (SHA-1 only) | – | inadequate | Tampering with a manifest attachment is invisible to FHIR validation (verified). | SHA-256 in an identifier, checked by L2-MANIFEST | possibly |
| G-13 | Execution environment and software dependencies | `Device` (software), `Device.version` | – | partial | No structured SBOM linkage | Manifest attachment | TBD |
