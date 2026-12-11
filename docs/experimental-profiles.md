# Experimental profiles: enforcing the mandatory AIAST label

> **EXPERIMENTAL.** These profiles are a research proposal of the life2vec-fhir project. They are **not** HL7 artifacts and **not** part of `hl7.fhir.uv.aitransparency`. They are published under the project's `example.org` namespace with `status: draft` and `experimental: true`.

## Why (gap G-22)
AI Transparency IG 1.0.0 **does** require the label. Its requirements page says: "Any Resource **SHALL** have the code `AIAST` in `.meta.security`", and the Transparency Creator "**SHALL** apply the label to every AI-influenced Resource". (An earlier version of this page said the IG never constrains the label. That was wrong: it was based on the StructureDefinitions alone.)

The gap is **enforcement**. The requirement applies to any resource type, so it is stated in narrative and in no profile. The only machine check is the AI-Provenance invariant `ai-target-aiast`, which has severity *warning*. As a result:
* the HL7 validator reports an AI output without AIAST as **conformant**, with a warning;
* HAPI FHIR **stores** an AI output without AIAST.

These profiles make the IG's own SHALL checkable for the three resource types this project produces. Must Support on its own would not do that, because it does not change cardinality (`0..*`). The label is therefore both **required (1..1)** and **Must Support**.

## What
Package `life2vec-fhir.experimental#0.1.0`. Source: `adapters/fhir/experimental_profiles.py`. Generated definitions: `fhir/profiles/`.

| Profile | Canonical | Base |
|---|---|---|
| L2VF-AI-Output-DocumentReference | `http://example.org/life2vec-fhir/StructureDefinition/L2VF-AI-Output-DocumentReference` | DocumentReference |
| L2VF-AI-Output-Observation | `…/L2VF-AI-Output-Observation` | Observation (used from Phase 4) |
| L2VF-AI-Output-RiskAssessment | `…/L2VF-AI-Output-RiskAssessment` | RiskAssessment (used from Phase 4) |

Each profile constrains only the following:
* `meta` is 1..1, Must Support.
* `meta.security` is 1..*, Must Support, sliced by value on `system` and `code` (open).
* `meta.security:AIAST` is **1..1, Must Support**, with `system` fixed to `http://terminology.hl7.org/CodeSystem/v3-ObservationValue` and `code` fixed to `AIAST`.

### Must Support obligations
R4 cannot express obligations in a machine-readable way, so they are stated in the slice comment:

| Actor | Obligation | Verified by |
|---|---|---|
| Producer (the IG's Transparency Creator) | SHALL populate AIAST on every resource an AI model produced or influenced (the IG's own SHALL) | L1 (this profile), L2-AIAST-COVERED, L2-AIAST-TARGET, L2-AIAST-PROFILE |
| Server | SHALL persist the label unchanged, and SHALL support `_security` search on it | `test_security_labels_survive_storage`, `test_security_search_returns_ai_outputs_only` |
| Consumer (the IG's Transparency Consumer) | SHALL recognise the label (IG). This project adds: SHALL display it wherever the resource is shown. | Phase 5 research UI (implemented; not yet checked visually) |

## Build and load
* `python -m adapters.fhir.experimental_profiles` writes a **byte-reproducible** package to `infrastructure/packages/life2vec-fhir.experimental-0.1.0.tgz` (fixed tar and gzip metadata; SHA-256 `0755c50d…`). `make setup`, `make up` and every validator run rebuild it from source.
* HL7 validator: loaded with `-ig /pkgs/life2vec-fhir.experimental-0.1.0.tgz`.
* HAPI: a `file://` implementation guide entry with `STORE_AND_INSTALL`.
  * HAPI parses the package and generates snapshots, and **enforces** the profiles.
  * It does **not** store the StructureDefinitions as searchable resources. Its package installer only installs `active` resources by default (`validate_resource_status_for_package_upload`), and these are deliberately `draft`.

## Results (2026-12-11; validator 7.0.7, HAPI 9.0.0)

| Case | Before (IG 1.0.0 only) | With experimental profile |
|---|---|---|
| AI output without AIAST, profile claimed | validator: pass (warning); HAPI: **stored** | validator: **error**; HAPI: **rejected (422)** |
| AI output without AIAST, profile *not* claimed | validator: pass (warning); HAPI: stored | unchanged: validator pass (warning), HAPI stores it. L2 catches it (L2-AIAST-PROFILE, L2-AIAST-TARGET). |
| Valid demo bundle | pass | pass (0 errors, 1 warning: G-16) |

## Limitations
* **A profile only binds when claimed.** A producer that omits both the label and the `meta.profile` claim is still conformant at L1 and accepted by HAPI.
  * In this project, L2-AIAST-PROFILE requires every AI-Provenance target and every AIAST resource to claim the profile.
  * A general fix needs the requirement to sit where it cannot be avoided. Examples: an IG-level conformance rule ("an AI-Provenance target SHALL conform to an AI-output profile"), an `ai-target-aiast` invariant with error severity, or server configuration that requires the profile for given resource types.
* The profiles must be listed per resource type. The IG would need one per type it wants to cover, or a different mechanism.
* Must Support obligations are prose only in R4. R5 or the obligation extension would make them computable.
* This proposal reflects one research project's requirements and has not been reviewed by HL7.
