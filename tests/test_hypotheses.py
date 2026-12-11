"""Hypothesis engine: statistics, ground-truth recovery, determinism, required fields, FHIR mapping."""

import json
import re

import numpy as np
import pytest

from adapters.fhir import terminology as t
from adapters.fhir.experimental_profiles import profile_url
from data.synthetic.generator import GeneratorConfig, generate
from hypotheses import stats
from hypotheses.engine import AnalysisConfig, run
from hypotheses.features import person_table
from provenance.graph import build_graph, key, trace_back


# --- statistics -------------------------------------------------------------------------------

def test_rate_ratio_known_values():
    exposed = np.array([1] * 100 + [0] * 100)
    outcome = np.array([1] * 20 + [0] * 80 + [1] * 10 + [0] * 90)
    r = stats.rate_ratio(exposed, outcome)
    assert r["rr"] == pytest.approx(2.0)
    assert r["ci95"][0] < 2.0 < r["ci95"][1] and r["ci95"][0] > 0.9
    assert 0 < r["p"] < 0.1


def test_mantel_haenszel_single_stratum_equals_crude():
    rng = np.random.default_rng(0)
    e, o = rng.random(500) < 0.4, rng.random(500) < 0.2
    assert stats.mantel_haenszel_rr(e, o, np.zeros(500))["rr"] == pytest.approx(stats.rate_ratio(e, o)["rr"])


def test_benjamini_hochberg():
    # sorted p = 0.01, 0.03, 0.04, 0.5 -> 0.04, 0.06, 0.0533, 0.5 -> step-up minimum 0.04, 0.0533, 0.0533, 0.5
    assert stats.benjamini_hochberg([0.01, 0.04, 0.03, 0.5]) == pytest.approx([0.04, 0.16 / 3, 0.16 / 3, 0.5])


def test_bootstrap_auc_perfect_separation():
    y = np.array([0] * 20 + [1] * 20)
    assert stats.bootstrap_auc(y, y.astype(float), seed=1, n_boot=50)["auc"] == 1.0


# --- ground truth: the source-data pipeline recovers a planted relationship and respects the null

@pytest.fixture(scope="module")
def large_table(tmp_path_factory):
    # The planted R4 effect is attenuated at person level; at n=4000 its CI still crossed 1, so the
    # recovery test needs a larger population (power, not a looser criterion)
    ds = generate(GeneratorConfig(n_persons=10000, seed=21), tmp_path_factory.mktemp("big"))
    return person_table(ds, "2026-01-01")


def test_planted_r4_is_recovered_from_source_data(large_table):
    """R4 doubles the *monthly* inpatient probability; at person level ("any inpatient stay in two years")
    the ratio is attenuated, so only the direction and a CI excluding 1 are asserted."""
    r = stats.rate_ratio(large_table.chronic_d03_before.to_numpy(), large_table.inpatient_followup.to_numpy())
    assert r["rr"] > 1 and r["ci95"][0] > 1


def test_negative_control_region_shows_no_association(large_table):
    """N1 is a planted null. Judged per test, one of three outcomes reaches nominal p=0.034 for seed 21
    (a chance finding: same after age/sex adjustment, absent for seeds 22-24), so the family is judged
    after Benjamini-Hochberg correction, as the engine does."""
    outcomes = ("d07_followup", "d03_followup", "inpatient_followup")
    p = [stats.rate_ratio(large_table.region_r01.to_numpy(), large_table[o].to_numpy())["p"] for o in outcomes]
    assert min(stats.benjamini_hochberg(p)) > 0.05


def test_exposures_use_only_events_before_threshold(lineage_env):
    store = lineage_env["store"]
    gen = store.find(kind="data-generation")[-1]
    from pathlib import Path

    table = person_table(Path(gen.outputs["dataset_dir"]), "2026-01-01")
    import pandas as pd

    h = pd.read_csv(Path(gen.outputs["dataset_dir"]) / "health.csv", parse_dates=["RECORD_DATE"])
    after_only = set(h[(h.DIAGNOSIS == "SYN_D03") & (h.RECORD_DATE >= "2026-01-01")].USER_ID) - \
        set(h[(h.DIAGNOSIS == "SYN_D03") & (h.RECORD_DATE < "2026-01-01")].USER_ID)
    assert not table.loc[sorted(after_only), "chronic_d03_before"].any()


# --- engine -----------------------------------------------------------------------------------

REQUIRED = ["id", "statement", "population", "variables", "statistical_method", "sample_size", "effect_size",
            "uncertainty", "supporting_evidence", "model_version", "dataset", "analysis_run_id",
            "known_confounders", "multiple_testing", "validation_status", "ground_truth_check"]
CAUSAL = re.compile(r"\b(causes?|caused|leads? to|results? in|because of|effect of)\b", re.I)


@pytest.fixture(scope="module")
def hypotheses(lineage_env):
    return json.loads((lineage_env["analysis_dir"] / "hypotheses.json").read_text())


def test_at_least_one_hypothesis_with_all_required_fields(hypotheses):
    assert hypotheses
    for h in hypotheses:
        for field in REQUIRED:
            assert h.get(field) not in (None, "", {}, []), (h["id"], field)
        assert h["validation_status"].startswith("exploratory")
        assert not CAUSAL.search(h["statement"]), h["statement"]
        assert h["supporting_evidence"]["source_data"]["crude"]["n"] == h["sample_size"]


def test_outputs_are_strict_json(lineage_env):
    for name in ("hypotheses.json", "evidence.json"):
        json.loads((lineage_env["analysis_dir"] / name).read_text(),
                   parse_constant=lambda c: pytest.fail(f"{name} contains non-standard JSON constant {c}"))


def test_engine_is_deterministic(lineage_env, hypotheses, tmp_path):
    _, again = run(lineage_env["store"], lineage_env["inference_run_id"],
                   AnalysisConfig(n_boot=200, min_cluster_size=10), out_root=tmp_path)
    other = json.loads((tmp_path / again.run_id / "hypotheses.json").read_text())
    strip = lambda hs: [{k: v for k, v in h.items() if k != "analysis_run_id"} for h in hs]
    assert strip(other) == strip(hypotheses)


def test_analysis_manifest(lineage_env):
    m = lineage_env["analysis"]
    assert m.kind == "analysis" and m.model is not None
    assert m.inputs["inference_run_id"] == lineage_env["inference_run_id"]
    assert set(m.output_checksums) == {"hypotheses.json", "evidence.json"}


def test_engine_rejects_tampered_embeddings(lineage_env, tmp_path):
    from pathlib import Path
    import shutil

    inf = lineage_env["store"].read(lineage_env["inference_run_id"])
    path = Path(inf.outputs["output_dir"]) / "embeddings.npz"
    backup = tmp_path / "e.npz"
    shutil.copy(path, backup)
    try:
        with open(path, "ab") as f:
            f.write(b"\0")
        with pytest.raises(ValueError, match="checksum"):
            run(lineage_env["store"], lineage_env["inference_run_id"], out_root=tmp_path)
    finally:
        shutil.copy(backup, path)


# --- FHIR mapping of research outputs ---------------------------------------------------------

def _labels(r):
    return {s["code"] for s in r["meta"]["security"]}


def test_source_statistics_are_labelled_because_ai_selected_them(built):
    """IG requirements: a resource "influenced by AI in any way SHALL carry" AIAST. The values are
    computed without AI, but an AI-derived pattern chose the test (G-24)."""
    assert built.roles["source_statistics"]
    for o in built.roles["source_statistics"]:
        assert "AIAST" in _labels(o) and o["status"] == "final"
        assert o["meta"]["profile"] == [profile_url("Observation")]
        assert "without AI" in o["note"][0]["text"]


def test_ai_outputs_are_labelled_preliminary_and_profiled(built):
    outputs = built.roles["ai_findings"] + built.roles["hypotheses"] + \
        ([built.roles["risk_assessment"]] if "risk_assessment" in built.roles else [])
    for o in outputs:
        assert "AIAST" in _labels(o), key(o)
        assert o["status"] == "preliminary"
        assert o["meta"]["profile"] == [profile_url(o["resourceType"])]


def test_hypotheses_cite_both_ai_and_source_evidence(built):
    ai = {key(o) for o in built.roles["ai_findings"]}
    src = {key(o) for o in built.roles["source_statistics"]}
    for h in built.roles["hypotheses"]:
        refs = {d["reference"] for d in h["derivedFrom"]}
        assert refs & ai and refs & src
        assert "valueString" in h and h["category"][0]["text"].startswith("candidate research hypothesis")


def test_separate_provenance_for_source_statistics_and_ai_analysis(built):
    """Both are AI-Provenance (the IG requires it for AI-influenced resources), but in the source
    statistics the AI systems are informants and a non-AI engine performed the computation."""
    src, ai = built.roles["prov_source_statistics"], built.roles["prov_analysis"]
    assert src["meta"]["profile"] == ai["meta"]["profile"] == [t.PROFILE_AI_PROVENANCE]
    assert {x["reference"] for x in src["target"]} == {key(o) for o in built.roles["source_statistics"]}

    def types(p, ai_role):
        return {a["type"]["coding"][0]["code"] for a in p["agent"] if ("role" in a) == ai_role}
    assert types(src, True) == {"informant"} and types(src, False) == {"performer"}
    assert types(ai, True) == {"author"} and types(ai, False) == {"assembler"}
    assert {a["who"]["reference"] for a in ai["agent"] if "role" in a} == \
        {key(built.roles["model"]), key(built.roles["analysis_ai"])}


def test_ai_findings_carry_confidence_and_ai_performer(built):
    """AI Confidence (IG 1.0.0) holds the 95% CI; performer names the AI via alternate-reference (G-25)."""
    for o in built.roles["ai_findings"]:
        conf = [e for e in o.get("extension", []) if e["url"] == t.EXT_AI_CONFIDENCE]
        if conf:
            rng = conf[0]["valueRange"]
            assert rng["low"]["value"] <= rng["high"]["value"]
        alt = o["performer"][0]["extension"][0]
        assert alt["url"] == t.EXT_ALTERNATE_REFERENCE
        assert alt["valueReference"]["reference"] == key(built.roles["analysis_ai"])
    assert any(e["url"] == t.EXT_AI_CONFIDENCE for o in built.roles["ai_findings"] for e in o.get("extension", []))


def test_hypothesis_traces_back_to_data_generation(built, bundle):
    path = trace_back(build_graph(bundle), key(built.roles["hypotheses"][0]))
    for role in ("prov_analysis", "model", "embeddings_doc", "prov_inference", "prov_training",
                 "dataset_doc", "prov_data_generation", "analysis_manifest"):
        assert key(built.roles[role]) in path, role
