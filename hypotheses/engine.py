"""Exploratory hypothesis engine over life2vec embeddings and synthetic source data.

Pipeline (all deterministic given the seed; no external LLM, hypothesis text is templated
from computed values):

1. AI-derived discovery: k-means clusters in embedding space; clusters with elevated
   follow-up outcome risk; the source-data features that characterise those clusters.
2. Source-data comparison: each (feature, outcome) pair suggested by the model is tested
   directly in the source data (crude and age/sex-stratified Mantel-Haenszel risk ratio).
3. Baselines: the same outcome probes on a bag-of-counts representation and on age+sex.
4. Ground-truth check: candidates are compared with the simulator's planted relationships.

Every candidate is EXPLORATORY. Associations are observational and say nothing about causation.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from pydantic import BaseModel
from sklearn.cluster import KMeans
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import silhouette_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from data.synthetic.generator import sha256_file
from provenance.environment import REPO_ROOT, code_version, dependencies, execution_environment, portable_path
from provenance.manifest import DatasetRef, ExecutionManifest, ManifestStore

from . import stats
from .features import EXPOSURES, OUTCOMES, bag_of_counts, person_table

ENGINE_VERSION = "1.0.0"

# Simulator ground truth for (exposure, outcome) pairs; see data/synthetic/generator.py KNOWN_RELATIONSHIPS
GROUND_TRUTH = {
    ("recent_unemployment_onset", "d07_followup"): "R1 (planted, direct; only for onsets <12 months before follow-up events)",
    ("ever_unemployed", "d07_followup"): "R1 (planted, indirect via repeated unemployment)",
    ("chronic_d03_before", "inpatient_followup"): "R4 (planted, direct)",
    ("chronic_d03_before", "d03_followup"): "R3/R4 (prior chronic diagnosis recorded again at follow-up)",
    ("age_50_plus", "d03_followup"): "R3 (planted, direct)",
    ("age_50_plus", "inpatient_followup"): "R3 + R4 (planted, indirect via chronic diagnosis)",
    ("inpatient_before", "inpatient_followup"): "R4 (planted, indirect via chronic diagnosis)",
    ("basic_education", "d07_followup"): "R5 + R1 (planted, indirect via job loss)",
}
KNOWN_CONFOUNDERS = ["age", "sex", "education (affects unemployment, R5)", "chronic diagnosis status"]


class AnalysisConfig(BaseModel):
    seed: int = 0
    pooling: str = "mean"
    k_range: tuple[int, int] = (2, 8)
    alpha: float = 0.05
    n_boot: int = 1000
    cv_folds: int = 5
    max_hypotheses: int = 10
    min_cluster_size: int = 20


def _ground_truth(exposure: str, outcome: str) -> str:
    if exposure == "region_r01":
        return "contradicts N1 (planted null): any association is spurious"
    return GROUND_TRUTH.get((exposure, outcome), "no planted relationship: indirect, confounded or spurious")


def _finite(obj):
    """Strict-JSON copy: non-finite floats (e.g. a risk ratio with no events among the unexposed)
    become None; FHIR decimals and JSON cannot represent them."""
    if isinstance(obj, float):
        return obj if np.isfinite(obj) else None
    if isinstance(obj, (np.floating, np.integer)):
        return _finite(obj.item())
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_finite(v) for v in obj]
    return obj


def _fmt(x: float) -> str:
    return f"{x:.2f}" if np.isfinite(x) else "undefined (no events in a comparison group)"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _probe(X: np.ndarray, y: np.ndarray, cfg: AnalysisConfig) -> dict:
    if y.sum() < cfg.cv_folds:
        return {"auc": None, "note": "too few positive cases for cross-validation"}
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, C=0.1))
    folds = StratifiedKFold(cfg.cv_folds, shuffle=True, random_state=cfg.seed)
    score = cross_val_predict(model, X, y, cv=folds, method="predict_proba")[:, 1]
    return {**stats.bootstrap_auc(y, score, cfg.seed, cfg.n_boot), "scores": score}


def run(store: ManifestStore, inference_run_id: str, cfg: AnalysisConfig = AnalysisConfig(),
        out_root: Path = Path("var/analyses")) -> tuple[Path, ExecutionManifest]:
    started = _now()
    run_id = str(uuid.uuid4())
    inference = store.read(inference_run_id)
    preprocessing = store.read(inference.inputs["preprocessing_run_id"])
    generation = next(m for m in reversed(store.find(kind="data-generation"))
                      if m.dataset.checksum_sha256 == inference.dataset.checksum_sha256)
    dataset_dir = Path(generation.outputs["dataset_dir"])
    dataset_dir = dataset_dir if dataset_dir.is_absolute() else REPO_ROOT / dataset_dir
    emb_path = Path(inference.outputs["output_dir"])
    emb_path = (emb_path if emb_path.is_absolute() else REPO_ROOT / emb_path) / inference.outputs["embeddings"]["file"]
    if sha256_file(emb_path) != inference.output_checksums["embeddings.npz"]:
        raise ValueError("embeddings file does not match its inference manifest checksum")

    threshold = preprocessing.parameters["temporal_separation"]["model_input_before"]
    emb = np.load(emb_path)
    ids = emb["person_id"].astype(int)
    E = emb[cfg.pooling]
    table = person_table(dataset_dir, threshold).loc[ids]
    strata = table.stratum.to_numpy()

    # --- 1. AI-derived discovery: clusters in embedding space ---------------------------------
    Z = StandardScaler().fit_transform(E)
    silhouettes = {}
    for k in range(cfg.k_range[0], cfg.k_range[1] + 1):
        labels = KMeans(k, n_init=10, random_state=cfg.seed).fit_predict(Z)
        silhouettes[k] = float(silhouette_score(Z, labels, random_state=cfg.seed))
    k_best = max(silhouettes, key=silhouettes.get)
    clusters = KMeans(k_best, n_init=10, random_state=cfg.seed).fit_predict(Z)

    cluster_outcome = []
    for c in range(k_best):
        member = clusters == c
        if member.sum() < cfg.min_cluster_size:
            continue
        for o in OUTCOMES:
            cluster_outcome.append({"cluster": c, "outcome": o, "cluster_size": int(member.sum()),
                                    **stats.rate_ratio(member, table[o].to_numpy())})
    for row, q in zip(cluster_outcome, stats.benjamini_hochberg([r["p"] for r in cluster_outcome])):
        row["q_bh"] = q

    # Characterise every elevated-risk cluster by its enriched source-data features
    candidates = []
    for co in sorted((r for r in cluster_outcome if r["rr"] > 1), key=lambda r: r["p"]):
        member = clusters == co["cluster"]
        enrich = [{"exposure": f, **stats.rate_ratio(member, table[f].to_numpy())} for f in EXPOSURES]
        # RR of cluster membership by feature presence: is the feature over-represented in the cluster?
        for e in enrich:
            prev_in, prev_out = table[e["exposure"]][member].mean(), table[e["exposure"]][~member].mean()
            e.update({"prevalence_in_cluster": float(prev_in), "prevalence_outside": float(prev_out)})
        for e, q in zip(enrich, stats.benjamini_hochberg([e["p"] for e in enrich])):
            e["q_bh"] = q
        top = [e for e in sorted(enrich, key=lambda e: e["p"]) if e["prevalence_in_cluster"] > e["prevalence_outside"]][:3]
        for e in top:
            candidates.append({"cluster_outcome": co, "enrichment": e})

    # --- 2. Source-data comparison for each model-suggested (feature, outcome) pair -----------
    seen, hypotheses = set(), []
    pairs = [(c["enrichment"]["exposure"], c["cluster_outcome"]["outcome"], c) for c in candidates]
    source_tests = {}
    for f, o, _ in pairs:
        if (f, o) not in source_tests:
            x, y = table[f].to_numpy(), table[o].to_numpy()
            source_tests[(f, o)] = {"crude": stats.rate_ratio(x, y), "adjusted": stats.mantel_haenszel_rr(x, y, strata)}
    qs = stats.benjamini_hochberg([v["crude"]["p"] for v in source_tests.values()])
    for (key, v), q in zip(source_tests.items(), qs):
        v["crude"]["q_bh"] = q

    # --- 3. Baselines: outcome probes --------------------------------------------------------
    B = bag_of_counts(dataset_dir, threshold, ids)
    demo = np.column_stack([table.age_at_threshold, table.female.astype(int)])
    probes = {}
    for o in OUTCOMES:
        y = table[o].to_numpy().astype(int)
        probes[o] = {name: _probe(X, y, cfg) for name, X in
                     (("embedding", E), ("bag_of_counts", B), ("age_sex", demo))}

    # --- 4. Hypotheses ----------------------------------------------------------------------
    for f, o, cand in pairs:
        if (f, o) in seen or len(hypotheses) >= cfg.max_hypotheses:
            continue
        seen.add((f, o))
        co, en, src = cand["cluster_outcome"], cand["enrichment"], source_tests[(f, o)]
        crude, adj = src["crude"], src["adjusted"]
        supported = crude["q_bh"] < cfg.alpha and crude["ci95"][0] > 1
        model_signal = co["q_bh"] < cfg.alpha and en["q_bh"] < cfg.alpha
        hid = f"H-{len(hypotheses) + 1:02d}"
        hypotheses.append({
            "id": hid,
            "statement": (f"Persons with '{EXPOSURES[f].lower()}' may have a higher risk of "
                          f"'{OUTCOMES[o].lower()}' (source-data RR {_fmt(crude['rr'])}, 95% CI "
                          f"{_fmt(crude['ci95'][0])}-{_fmt(crude['ci95'][1])}). Suggested because embedding cluster "
                          f"{co['cluster']} has elevated follow-up risk (RR {_fmt(co['rr'])}) and over-represents "
                          f"this feature ({en['prevalence_in_cluster']:.0%} vs {en['prevalence_outside']:.0%})."),
            "type": "exploratory association hypothesis (not causal)",
            "population": f"All {len(ids)} synthetic persons in dataset {inference.dataset.dataset_id}; exposures "
                          f"before {threshold}, outcomes from {threshold} to end of observation",
            "variables": {"exposure": {"name": f, "definition": EXPOSURES[f]},
                          "outcome": {"name": o, "definition": OUTCOMES[o]}},
            "statistical_method": "k-means clustering of standardised person embeddings (k by silhouette); "
                                  "cluster-outcome and cluster-feature risk ratios (Fisher exact); direct "
                                  "source-data test: crude risk ratio (Fisher exact) and Mantel-Haenszel risk "
                                  "ratio stratified by age band and sex",
            "sample_size": crude["n"],
            "effect_size": {"source_rr_crude": crude["rr"], "source_rr_ci95": crude["ci95"],
                            "source_rr_age_sex_adjusted": adj["rr"], "source_rr_adjusted_ci95": adj["ci95"]},
            "uncertainty": {"p": crude["p"], "q_bh": crude["q_bh"],
                            "events_exposed": crude["events_exposed"], "events_unexposed": crude["events_unexposed"]},
            "multiple_testing": f"Benjamini-Hochberg across {len(cluster_outcome)} cluster-outcome tests, "
                                f"{len(EXPOSURES)} feature-enrichment tests per cluster, and {len(source_tests)} "
                                "source-data tests; candidates are ranked post hoc, so q-values are optimistic",
            "supporting_evidence": {"model_derived": {"cluster_outcome": co, "cluster_enrichment": en},
                                    "source_data": src,
                                    "outcome_probe_auc": {k: {kk: vv for kk, vv in v.items() if kk != "scores"}
                                                          for k, v in probes[o].items()}},
            "model_signal_significant": model_signal,
            "source_data_supports": supported,
            "known_confounders": KNOWN_CONFOUNDERS,
            "ground_truth_check": _ground_truth(f, o),
            "validation_status": "exploratory - not validated",
            "model_version": inference.model.version,
            "dataset": {"id": inference.dataset.dataset_id, "version": inference.dataset.version,
                        "checksum_sha256": inference.dataset.checksum_sha256},
            "analysis_run_id": run_id,
        })

    out = (out_root / run_id).resolve()
    out.mkdir(parents=True)
    evidence = {
        "synthetic": True,
        "embedding_pooling": cfg.pooling,
        "clustering": {"k_silhouette": silhouettes, "k_selected": k_best,
                       "cluster_sizes": {int(c): int((clusters == c).sum()) for c in range(k_best)}},
        "cluster_outcome_tests": cluster_outcome,
        "source_data_tests": [{"exposure": f, "outcome": o, **v} for (f, o), v in source_tests.items()],
        "outcome_probes": {o: {k: {kk: vv for kk, vv in v.items() if kk != "scores"} for k, v in p.items()}
                           for o, p in probes.items()},
        "outcome_prevalence": {o: float(table[o].mean()) for o in OUTCOMES},
        "risk_scores": {o: {"mean": float(np.mean(probes[o]["embedding"]["scores"])),
                            "top_quintile_mean": float(np.mean(np.sort(probes[o]["embedding"]["scores"])[-len(ids) // 5:])),
                            "top_quintile_observed": float(table[o].to_numpy()[np.argsort(probes[o]["embedding"]["scores"])[-len(ids) // 5:]].mean()),
                            "rest_observed": float(table[o].to_numpy()[np.argsort(probes[o]["embedding"]["scores"])[:-len(ids) // 5]].mean())}
                        for o in OUTCOMES if probes[o]["embedding"].get("auc") is not None},
    }
    (out / "hypotheses.json").write_text(json.dumps(_finite(hypotheses), indent=2, allow_nan=False) + "\n")
    (out / "evidence.json").write_text(json.dumps(_finite(evidence), indent=2, allow_nan=False) + "\n")
    manifest = ExecutionManifest(
        run_id=run_id, kind="analysis", status="succeeded", started_at=started, ended_at=_now(),
        task_definition="Exploratory hypothesis generation from person embeddings and synthetic source data "
                        "(clustering, cohort comparison, outcome probes vs baselines, source-data tests)",
        random_seed=cfg.seed, parameters={"engine_version": ENGINE_VERSION, **cfg.model_dump()},
        dataset=DatasetRef(**inference.dataset.model_dump()), model=inference.model,
        preprocessing_version=inference.preprocessing_version, token_vocabulary=inference.token_vocabulary,
        inputs={"inference_run_id": inference_run_id, "preprocessing_run_id": preprocessing.run_id,
                "embeddings": {"file": inference.outputs["embeddings"]["file"],
                               "sha256": inference.output_checksums["embeddings.npz"]}},
        outputs={"output_dir": portable_path(out), "n_hypotheses": len(hypotheses), "k_selected": k_best},
        output_checksums={"hypotheses.json": sha256_file(out / "hypotheses.json"),
                          "evidence.json": sha256_file(out / "evidence.json")},
        metrics={o: {k: v.get("auc") for k, v in p.items()} for o, p in probes.items()},
        code=code_version(), dependencies=dependencies(), environment=execution_environment(),
        human_involvement="none",
        limitations=["All hypotheses are exploratory, generated from SYNTHETIC data, and observational.",
                     "Cluster analysis uses embeddings of persons from all splits; the model never saw follow-up "
                     "events, but cluster structure was fitted on the same persons it describes.",
                     "Candidate pairs are selected post hoc; reported q-values do not fully account for selection.",
                     "Small numbers of follow-up events give wide confidence intervals."],
    )
    (out / "analysis_manifest.json").write_text(manifest.model_dump_json(indent=2))
    return out, manifest
