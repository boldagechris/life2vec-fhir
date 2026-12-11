"""Phase 6 evaluation methods: completeness, round-trip comparison, reproducibility comparison
and the G-12 governance variants. The evaluation results themselves are in docs/results/."""

import json
import shutil
import subprocess

import pytest

from adapters.fhir import terminology as t
from adapters.fhir.bundle import collection
from evaluation import completeness, governance, interoperability, reproducibility
from provenance.graph import key


@pytest.fixture
def manifests(lineage_env, built):
    from provenance.lineage import resolve

    L = resolve(lineage_env["store"], lineage_env["inference_run_id"])
    return {"inference": L.inference, "analysis": L.analyses[-1], "training": L.training,
            "preprocessing": L.preprocessing, "data-generation": L.data_generation}


def test_model_version_is_content_derived(lineage_env, built):
    """A rerun that reproduces the checkpoint must not give the same Device a second version."""
    from provenance.lineage import resolve

    training = resolve(lineage_env["store"], lineage_env["inference_run_id"]).training
    assert training.model.version.endswith(training.model.checkpoint_sha256[:8])
    assert training.run_id[:8] not in training.model.version


def test_every_ai_output_traces_back_through_the_full_chain(bundle, built, manifests):
    report = completeness.evaluate(bundle, built.roles, manifests)
    assert len(report["outputs"]) == sum(1 for e in bundle["entry"]
                                         if any(s["code"] == "AIAST" for s in e["resource"]["meta"]["security"]))
    for o in report["outputs"]:
        assert all(step["reachable_via_fhir"] for step in o["chain"]), o["output"]
        assert not o["unresolved_on_trace"]
        levels = {f["field"]: f["level"] for f in o["fields"]}
        assert levels["Execution start time"] == "structured"  # Provenance.occurredPeriod
        assert levels["Run identifier"] == "convention"  # project identifier system
        # Every recorded value is reachable at least as attachment: nothing is lost in export
        assert "absent" not in levels.values(), o["output"]


def test_completeness_detects_a_broken_chain(bundle, built, manifests):
    """Removing the training Provenance is detected; the training manifest stays reachable through
    the model card's context.related (a second path), but not once that link is cut too."""
    cut = key(built.roles["prov_training"])
    bundle["entry"] = [e for e in bundle["entry"] if key(e["resource"]) != cut]
    report = completeness.evaluate(bundle, built.roles, manifests)
    for o in report["outputs"]:
        assert {s["step"] for s in o["chain"] if not s["reachable_via_fhir"]} == {"Training Provenance"}

    card = next(e["resource"] for e in bundle["entry"] if key(e["resource"]) == key(built.roles["model_card"]))
    training_doc = key(built.roles["training_manifest"])
    card["context"]["related"] = [x for x in card["context"]["related"] if x["reference"] != training_doc]
    report = completeness.evaluate(bundle, built.roles, manifests)
    for o in report["outputs"]:
        broken = {s["step"] for s in o["chain"] if not s["reachable_via_fhir"]}
        assert "Training execution (manifest)" in broken


def test_short_values_need_a_matching_key():
    """'1.0.0' in some unrelated element must not count as the dataset version."""
    res = {"resourceType": "Device", "id": "x", "version": [{"type": {"text": "generator"}, "value": "1.0.0"}],
           "identifier": [{"system": "urn:other", "value": "1.0.0"}]}
    index = completeness.Index([res])
    assert index.locate("dataset.version", "1.0.0") == ("absent", [])
    labelled = {"resourceType": "Device", "id": "y", "version": [{"type": {"text": "version"}, "value": "1.0.0"}]}
    assert completeness.Index([labelled]).locate("dataset.version", "1.0.0")[0] == "convention"
    long_id = "a9291dc2-ac87-4dc8-a786-433c8bb524f2"
    hashed = {"resourceType": "DocumentReference", "id": "z",
              "identifier": [{"system": t.SYS_RUN_ID, "value": long_id}]}
    assert completeness.Index([hashed]).locate("run_id", long_id)[0] == "convention"
    coded = {"resourceType": "Provenance", "id": "p", "agent": [{"type": {"coding": [{"code": "performer"}]}}]}
    assert completeness.Index([coded]).locate("parameters.hparams.attention_type", "performer") == ("absent", [])


def test_roundtrip_ignores_server_meta_and_label_order(bundle):
    remote = json.loads(json.dumps(bundle))
    res = remote["entry"][0]["resource"]
    res["meta"].update({"versionId": "3", "lastUpdated": "2026-01-01T00:00:00Z"})
    res["meta"]["security"].reverse()
    assert interoperability.roundtrip(bundle, remote)["differing"] == {}
    remote["entry"][1]["resource"]["text"]["div"] += " "
    assert list(interoperability.roundtrip(bundle, remote)["differing"]) == [key(remote["entry"][1]["resource"])]


def test_reproducibility_compare_of_identical_workspaces(lineage_env, built, tmp_path):
    # Own workspaces: other tests add runs to the shared session store, and compare() takes the latest
    a, b = tmp_path / "a", tmp_path / "b"
    shutil.copytree(lineage_env["var"] / "manifests", a / "manifests")
    latest = reproducibility.ManifestStore(a / "manifests").find(kind="inference")[-1].run_id
    (a / "fhir" / latest).mkdir(parents=True)
    (a / "fhir" / latest / "bundle.json").write_text(json.dumps(collection(built.resources, latest)))
    shutil.copytree(a, b)
    result = reproducibility.compare(a, b)
    assert all(a["identical"] for k, a in result["artefacts"].items() if "re-hashed" not in k)
    assert result["fhir_export"]["differing_resources"] == 0
    assert all(not m["differing_fields"] for m in result["manifests"].values())


def test_governance_variants_use_only_base_elements(bundle, built):
    variants = governance.variants(bundle, built.roles)
    assert any(k.startswith("control") for k in variants)
    by_type = {r["resourceType"]: r for rs in variants.values() for r in rs}
    assert "PLACEHOLDER" in by_type["Organization"]["name"]  # never a real organisation
    assert by_type["Contract"]["term"][0]["offer"]  # 1..1 in R4
    sponsor = variants["responsibility: ResearchStudy.sponsor"][1]
    assert sponsor["sponsor"]["reference"].startswith("Organization/")
    restricted = variants["access restriction: confidentiality R + research compartment + DS4P obligation/refrain labels"][0]
    codes = {s["code"] for s in restricted["meta"]["security"]}
    assert {"AIAST", "R", "RESCOMPT", "NOREUSE", "NORDSCLCD"} <= codes


def test_output_control_screen_flags_small_cells(bundle):
    assert governance.output_control_screen(bundle, min_cell=0)["small_cells"] == []
    obs = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"
               and any(c["code"]["text"] in governance.COUNT_COMPONENTS for c in e["resource"].get("component", [])))
    comp = next(c for c in obs["component"] if c["code"]["text"] in governance.COUNT_COMPONENTS)
    comp["valueQuantity"]["value"] = 2
    flagged = governance.output_control_screen(bundle)["small_cells"]
    assert {"resource": key(obs), "component": comp["code"]["text"], "value": 2} in flagged


docker_ok = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@pytest.mark.slow
@pytest.mark.docker
@pytest.mark.skipif(not docker_ok, reason="Docker daemon not available")
def test_governance_variants_add_no_validator_errors(bundle, built):
    """G-12: responsibility, restriction and authorisation fit base R4 without new L1 errors."""
    report = governance.evaluate(bundle, built.roles)
    assert report["validator"]["executed"]
    for name, v in report["variants"].items():
        assert v["L1_errors_total"] == 0, (name, v["L1_issues_on_changed_resources"])
