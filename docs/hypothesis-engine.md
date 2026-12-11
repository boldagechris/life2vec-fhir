# Hypothesis engine (Phase 4)

`hypotheses/engine.py` (version 1.0.0) generates **exploratory** candidate hypotheses from person embeddings and the synthetic source data. It uses no external LLM: every statement is a template filled with computed values. Nothing it produces is a validated finding, and no output makes a causal claim.

## Method
1. **Source variables.** These are computed directly from the source tables, independently of the model (`hypotheses/features.py`).
   * 11 exposures from events *before* the corpus threshold (2026-01-01). These are the same events the model saw.
   * 3 outcomes from the follow-up window 2026-01-01 to 2027-12-31, which the model never saw.
   * One exposure, `region_r01`, is a negative control (planted null N1).
2. **AI-derived discovery.**
   * k-means on standardised mean-pooled embeddings, with k from 2 to 8 chosen by silhouette.
   * Follow-up risk ratio for each cluster against all others (Fisher exact test, Benjamini–Hochberg correction).
   * For each elevated-risk cluster, the 3 most over-represented exposures.
3. **Source-data comparison.** Each model-suggested exposure→outcome pair is tested directly in the source data, as a crude risk ratio (Katz CI, Fisher p, BH-corrected) and as a Mantel–Haenszel risk ratio stratified by age band and sex.
4. **Baselines.** Outcome probes use L2-regularised logistic regression with stratified 5-fold cross-validation and bootstrap AUC CIs. They are fitted on (a) the embeddings, (b) a bag-of-counts representation of the same pre-threshold events, and (c) age and sex alone.
5. **Ground-truth check.** Each candidate is compared with the simulator's planted relationships. This is possible only because the data are synthetic.

Each hypothesis records:
* identifier, statement and population;
* variables, method and sample size;
* effect size and uncertainty;
* supporting evidence (model-derived and source-data);
* model version, dataset version and analysis run;
* known confounders and multiple-testing notes;
* ground-truth check and validation status (always `exploratory - not validated`).

## Demo results
`make demo`: 1,000 persons, seed 42, model `…-42bf67ce`, checkpoint `5aa23fb5…`. Full outputs are in `docs/results/demo-hypotheses.json` and `demo-evidence.json`.

**Clustering.** k = 2 (silhouette 0.27; all other k ≤ 0.18), giving clusters of 512 and 488 persons. Only the SYN_D03 follow-up outcome differs between them: RR 3.81, q = 0.0005.

**Outcome probes** (cross-validated AUC, 95% bootstrap CI):

| Outcome (prevalence) | Embedding | Bag of counts | Age + sex |
|---|---|---|---|
| SYN_D07 (5.3%) | 0.46 (0.38–0.53) | 0.31 (0.23–0.39) | 0.50 (0.42–0.57) |
| SYN_D03 (4.0%) | 0.69 (0.60–0.77) | 0.70 (0.62–0.79) | 0.68 (0.60–0.77) |
| Inpatient (7.3%) | 0.48 (0.40–0.55) | 0.57 (0.50–0.64) | 0.54 (0.47–0.62) |

**The embeddings give no predictive advantage over simple baselines.** The SYN_D03 signal matches what age and sex alone achieve. The bag-of-counts AUC below 0.5 for SYN_D07 is a known artefact of cross-validation with rare outcomes and many features; it does not mean the predictions are reversed.

**Hypotheses**, grouped by what the two kinds of evidence show:

* **H-01:** `age_50_plus` → SYN_D03.
  * Model signal: yes. Source data: RR 3.61, q = 0.001.
  * Ground truth: **R3**, recovered.
* **H-03:** `chronic_d03_before` → SYN_D03.
  * Model signal: yes. Source data: RR 6.45, q < 0.001.
  * Ground truth: R3/R4 (re-recording of a chronic condition), so this result is partly trivial.
* **H-09:** `chronic_d03_before` → inpatient.
  * Model signal: no. Source data: RR 2.84, q = 0.002.
  * Ground truth: **R4**. The source data finds it, but the embeddings did not single it out.
* **H-02:** `recent_unemployment_onset` → SYN_D03.
  * Model signal: yes. Source data: RR 0.71, q = 1.0.
  * Ground truth: none. **The model-derived pattern is not supported by the source data.** The cluster is age-driven, and the feature only co-occurs with it.
* **H-06:** `region_r01` → SYN_D07.
  * Model signal: no. Source data: RR 0.97, q = 1.0.
  * Ground truth: N1 (null), correctly not supported.
* **H-04, H-05, H-07, H-08:** neither the model signal nor the source data supports them.

**Interpretation.**
* At this scale (1,000 persons, a 90 K-parameter model, 5 epochs) the embeddings mainly encode age.
* The engine recovers R3, and R4 only through the direct source test.
* It does **not** recover R1 (unemployment → SYN_D07). That is expected: R1's 12-month window mostly falls after the threshold, where the model has no input.
* H-02 is the methodological point. A significant embedding-derived pattern can point to a feature with no association with the outcome. The direct source-data comparison is what exposes it.

## FHIR representation
See `docs/fhir-mapping.md` §6.
* Source-data statistics are AIAST-labelled (since the Phase 6 IG review). Their values are computed without AI, but an AI-derived pattern chose the test, and the IG requires the label on every resource "influenced by AI in any way" (G-24). They keep status `final` and carry a note saying so. AI-derived findings, hypotheses and the RiskAssessment are AIAST-labelled, have status `preliminary`, and claim the experimental AI-output profile. AI-derived findings carry the IG's AI Confidence extension with their 95% CI.
* Hypotheses cite both kinds of evidence through `derivedFrom`.
* The analysis has two AI-Provenances. For the source statistics, the foundation model and the analysis models are `informant` agents and the non-AI engine is the `performer`. For the AI-influenced outputs, both AI systems are `author` agents (the learned clustering and probes are their own AI-Device, G-10) and the engine is the `assembler`.

## Limitations
* Exploratory only. Candidate pairs are selected post hoc, so reported q-values understate the true error rate.
* Clusters are fitted on the persons they describe (all splits). The model never saw follow-up events.
* Follow-up event counts are small (40–73), so confidence intervals are wide. Recovering R4 from the source data alone needs about 10,000 persons (`tests/test_hypotheses.py`).
* Confounding is handled only by age-band × sex stratification. Education and chronic status are listed as known confounders but not adjusted for.
