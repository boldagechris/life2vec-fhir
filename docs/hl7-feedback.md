# Feedback to HL7: AI Transparency on FHIR

Findings of this project that concern the guide itself, prepared for HL7. Status (2026-12-11): **submitted**. Pull request https://github.com/HL7/aitransparency-ig/pull/32; Jira FHIR-60140 (all four points in one issue).

Where to file:
* **Jira:** jira.hl7.org, project "FHIR Specification Feedback", specification "AI Transparency on FHIR". The guide's own change log uses that project's FHIR-nnnnn numbers.
* **Text changes:** a pull request to https://github.com/HL7/aitransparency-ig.

The editors' PRs reference Jira tickets, so a PR may be asked to link one.

| # | Gap | Kind | Vehicle |
|---|---|---|---|
| 1 | G-29 | Technical correction (example) | PR commit 1 + Jira |
| 2 | G-14 | Correction, **non-compatible** | PR commit 2 + Jira |
| 3 | G-24 | Clarification (question) | Jira |
| 4 | G-32 | Clarification / correction | Jira |

## Pull request

Branch `ai-provenance-discovery-and-severity`, two independent commits on `main` @ `253505b`. Either commit can be taken alone.

**Title:** AI Provenance discovery: use agent-role; ai-target-aiast severity error

> Two small corrections found while implementing the guide (1.0.0) in an open-source prototype:
>
> 1. **requirements.md, Discovery:** `Provenance?target=…&reason=AIAST` cannot work. R4 defines no `reason` search parameter on Provenance, and the guide defines none (HAPI FHIR 9.0.0 returns 400, "Unknown search parameter reason"). The example now uses `agent-role=http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS|Artificial-Intelligence`, which the AI Provenance profile requires on every AI Provenance.
> 2. **ai-target-aiast:** severity `#warning` → `#error`, matching "the Resources it targets SHALL still carry the AIAST label". All current examples still pass: their targets are labelled, or not resolvable, which the invariant allows by design. This is non-compatible, so it may belong in the next version rather than a technical correction.
>
> Happy to open Jira tickets if preferred.

## Jira issues

### 1. (G-29) Discovery example uses an undefined `reason` search parameter
* **Page:** requirements.html, Discovery.
* **Grouping:** Technical correction.

The example `GET [base]/Provenance?target=Observation/1234&reason=AIAST` cannot work:
* R4 defines no `reason` search parameter on Provenance; its parameters are agent, agent-role, agent-type, entity, location, patient, recorded, signature-type, target and when.
* This guide defines no SearchParameter.
* HAPI FHIR 9.0.0 returns HTTP 400 ("Unknown search parameter reason").

**Proposed change:** define a `reason` SearchParameter (`Provenance.reason`) in the guide, or change the example to `agent-role=http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS|Artificial-Intelligence`, which works on R4 servers.

### 2. (G-14) `ai-target-aiast` is a warning, contradicting the narrative SHALL
* **Artifact:** StructureDefinition-AI-Provenance, invariant `ai-target-aiast`.
* **Grouping:** Correction (non-compatible).

The requirements page says the resources an AI-Provenance targets "SHALL still carry the AIAST label". The invariant's own text says "shall", but it is defined with `severity: warning`, so a target without AIAST still conforms (HL7 validator 7.0.7).

**Proposed change:** set `severity: error`.

### 3. (G-24) Is AIAST required when AI only selected what was computed?
* **Page:** requirements.html, Labeling.
* **Grouping:** Clarification.

The labelling scope is stated two ways:
* "A Resource … that has been influenced by AI in any way SHALL carry the appropriate label."
* "A label identifies the Resource or element that AI produced or manipulated."

They diverge when an AI output only decides *what* to compute, for example an AI-derived pattern selecting which statistical test to run, while the value itself is computed without AI. The first sentence requires the label; the second does not.

**Proposed change:** state which applies. If such resources are labelled, say how the Provenance should express it. This project uses the AI agent with type `informant`, and the non-AI software as `performer`.

### 4. (G-32) Must Support is used but never defined
* **Artifacts:** AI-Device, AI-Provenance, AI-ModelCard.
* **Grouping:** Clarification.

FHIR R4 (`ElementDefinition.mustSupport`): when a profile marks an element Must Support, it "SHALL also make clear exactly what kind of 'support' is required". The guide marks Must Support on, among others:
* **AI-Device:** identifier, manufacturer, manufactureDate, deviceName, modelNumber, version, owner, contact, url, safety;
* **AI-Provenance:** target, occurred[x], agent, entity;
* **AI-ModelCard:** type, category, content, identifier, description.

Its pages do not say what a Transparency Creator or Consumer must do with them.

Several AI-Device Must Support elements also carry medical-device semantics that do not fit AI models:
* `Device.url` is "a network address on which the device may be contacted directly";
* `Device.safety` covers "safety characteristics about a medical device. For example devices containing latex";
* `Device.manufactureDate` is ambiguous when identical model weights are reproduced by several training runs.

**Proposed change:**
* Define Must Support per actor; the requirements page already defines a Transparency Creator and a Transparency Consumer.
* For AI-Device, say which elements apply to software models, or drop Must Support from those that do not.

## Outcome
* 2026-12-11: PR #32 opened (G-29, G-14): https://github.com/HL7/aitransparency-ig/pull/32
* 2026-12-11: Jira FHIR-60140 filed (Change Request, raised in 1.0.0; Related Artifact: AI Provenance; Related Page: Requirements). It holds all four points (G-29, G-14, G-24, G-32); the work group may split it.
* 2026-12-11: PR #32 linked to FHIR-60140 in a comment.
* Editors' decisions: pending.
