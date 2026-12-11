# Related work and positioning

Status: first pass, 2026-12-11. This is a web search, **not a systematic review**: no PubMed, Scopus or IEEE Xplore query, and no screening protocol.

How each entry was checked:
* **verified:** abstract and bibliographic data were read on the source page.
* **seen:** only search-result text was seen.
* **not read:** the page was behind a login or refused access.

Nothing here should be cited in a paper before it is read in full.

## 1. HL7 AI Transparency on FHIR itself
* **No published empirical evaluation found.** The searches surfaced:
  * NIST's programme page. NIST "contributes to authoring and technical review of the implementation guide" and aims to "provide measurement science expertise to help ensure the standard enables meaningful transparency" (verified): https://www.nist.gov/programs-projects/hl7-ai-transparency-fast-healthcare-interoperability-resources-fhir
  * CHAI's note on its model-card example and a Connectathon track for "implementation testing" (seen): https://www.chai.org/blog/chai-model-card-utilized-in-hl7-ai-transparency-on-fhir-implementation-guide
  * HL7 work-group minutes asking for more implementer guidance (seen): https://confluence.hl7.org/spaces/EHR/pages/345083101/2025-05-08+AI+Transparency+Sub-Group
* **Implication.** An empirical, tool-based evaluation of 1.0.0 is a plausible gap. That needs confirming with a systematic search, including Connectathon reports and chat.fhir.org.

## 2. FHIR-based AI transparency, other than the HL7 guide
* **EU AI Transparency Implementation Guide** (Adlberger; Master's thesis, University of Applied Sciences Upper Austria, Hagenberg). v0.1.0 draft, 2026-06-18, FHIR **R5** (verified, IG pages): https://fhir.hl7.at/r5-aist-trustworthyai-poc-pipeline/index.html
  * It defines custom profiles and 23 extensions for EU AI Act, GDPR and EHDS metadata, with AuditEvent for execution traces and ArtifactAssessment for human oversight.
  * It does **not** reference the HL7 guide, and has no resources for training runs, preprocessing or evaluation runs.
  * **Relation to this project:** complementary. It covers governance (our G-12, G-28, G-30) with new extensions. We test what HL7's guide and base R4 can carry *without* new extensions, and cover the model pipeline.
* **AI Product Passport.** Sinaci A.A. et al., "Enhancing Transparency and Traceability in Healthcare AI: The AI Product Passport", arXiv:2512.13702, 2025 (verified). Lifecycle documentation for heart-failure AI (AI4HF): purpose, data provenance, performance, deployment. FHIR integration is named as future work (seen).

## 3. Provenance of ML pipelines outside FHIR (the comparison this project lacks)
* **PROV-ML.** Souza R. et al., "Provenance Data in the Machine Learning Lifecycle in Computational Science and Engineering", arXiv:1910.04223, WORKS@SC 2019 (verified). A W3C PROV plus ML Schema representation of the learning-data, learning and model phases.
* **Workflow Run RO-Crate.** Leo S. et al., "Recording provenance of workflow runs with RO-Crate", PLOS ONE 19(9):e0309210, 2024, doi:10.1371/journal.pone.0309210 (verified). Run provenance at several granularities, implemented in six workflow systems, mapped to W3C PROV, with two ML use cases.
* **Two items not read:**
  * Git and MLflow provenance under a W3C PROV-compliant model, *Information Systems* 132 (2025) 102495 (not read, HTTP 403): https://www.sciencedirect.com/science/article/pii/S0306437924001534
  * Alban, Belhajjame and Grigori, a W3C PROV-aligned metamodel for end-to-end ML pipeline provenance, Springer chapter, 2026 (not read, login): https://link.springer.com/chapter/10.1007/978-3-032-26836-5_13
* **FAIR4ML** (RDA FAIR4ML Interest Group). A Schema.org extension for trained ML models: intended use, risks, training and test data, and later evaluation and hyperparameters. Draft v0.0.1 (2024), v0.1.0 on Zenodo (2024) (seen): https://w3id.org/fair4ml/0.0.1
* **Relevance.** These models have typed elements for runs, parameters, environments and datasets. That is exactly the 88–89% of spec §7 values that reach FHIR only as attachments here. Mapping the same §7 fields to PROV-ML or Workflow Run RO-Crate, with the completeness method of `evaluation/completeness.py`, would give the FHIR figure a reference point.

## 4. Requirements and reporting frameworks (benchmarks for "what is needed", RQ5)
* **TRIPOD+AI.** Collins et al., BMJ 2024;385:e078378 (seen; widely cited, but the BMJ page was not opened). A 27-item checklist for prediction models, including code access, data sources, how synthetic data were generated, and the full model.
* **US ONC HTI-1, decision support interventions (§170.315(b)(11)).** 31 source attributes for *predictive* DSIs, grouped into data, performance and organisational transparency (seen, ONC fact sheets; current rule text not checked). No FHIR representation was found in these sources: https://www.healthit.gov/sites/default/files/page/2024-05/DSI-Criterion-Resource-Guide_508.pdf
* **Foundation Model Transparency Index.** Bommasani R. et al., arXiv:2310.12941, 2023 (verified). 100 indicators over upstream resources, model and downstream use.
* **Relevance.** Each is a candidate requirement set. Measuring how many of its items AI Transparency on FHIR can carry, and at which level, would generalise our spec §7 analysis.

## 5. life2vec and population foundation models
* Savcisens G. et al., *Nature Computational Science* 4, 43–56 (2024), the model this prototype adapts (cited in README).
* Expert reactions question individual-level prediction claims, and the authors themselves caution against extrapolating. Access runs through Statistics Denmark (seen, press coverage: Scientific American, phys.org).
* No work was found on standardised provenance for life2vec-type models.

## 6. Labelling AI-generated content in health records
* "Tracing the Pen: Electronic Health Records Amid the Rise of Generative AI", *npj Digital Medicine*, 2026 (not read, login): a perspective on traceability of AI-generated EHR content: https://www.nature.com/articles/s41746-026-02508-6
* No 2025 empirical study of labelling AI content in EHRs was found.

## 7. Validator and server consistency (G-21, G-27)
* No peer-reviewed comparison of HAPI's validation with the HL7 validator was found; only practitioner reports (seen):
  * HAPI mailing list: https://groups.google.com/g/hapi-fhir/c/UuIBDwdWxZM
  * HAPI issue #5907: https://github.com/hapifhir/hapi-fhir/issues/5907
* A 2025 scoping review of FHIR mapping quality found automated validators used in 6 of 39 studies (seen): https://spj.science.org/doi/10.34133/csbj.0231

## Positioning, provisional
The combination does not appear in what was found so far:
* an **empirical** evaluation of HL7 AI Transparency 1.0.0 with the official validator and a real server;
* a **population foundation model** pipeline mixing health and non-health data;
* a **quantified** provenance-completeness measure;
* governance mapping without custom extensions.

Closest neighbours:
* the EU AI Transparency IG: R5, custom extensions, governance focus, no pipeline;
* the AI Product Passport: not FHIR-native yet;
* PROV-ML and RO-Crate: pipeline provenance, not healthcare interoperability.

**Update:** the PROV/RO-Crate comparison is done (`docs/evaluation.md` §3b). On the same records, a Process Run Crate 0.6 types 10–11 of the 23 spec §7 fields against FHIR's 4. Of these, 4 are robustly due to FHIR R4 and 5 could be narrowed with FHIR extensions; the causes are attributed field by field. One lineage, one profile, this project's own mappings. The proposed bridge is a Process Run Crate as the FHIR DocumentReference's attachment.

**Before claiming novelty:**
1. Run a systematic search: PubMed, Scopus, IEEE Xplore, ACM DL; HL7 Connectathon reports and chat.fhir.org.
2. Read sections 2–3 in full.
3. ~~Add the PROV-ML or RO-Crate comparison~~ (done for Workflow Run RO-Crate; PROV-ML not done).
