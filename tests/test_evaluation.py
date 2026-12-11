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
        assert all(step["reachable_via_fhir"] for step in o["chain"] if step["applicable"]), o["output"]
        assert not o["unresolved_on_trace"]
        levels = {f["field"]: f["level"] for f in o["fields"]}
        assert levels["Execution start time"] == "structured"  # Provenance.occurredPeriod
        assert levels["Run identifier"] == "convention"  # project identifier system
        # Every recorded value is reachable at least as attachment: nothing is lost in export
        assert "absent" not in levels.values(), o["output"]


def test_completeness_detects_a_broken_chain(bundle, built, manifests):
    """Removing the training Provenance is detected; the training manifest stays reachable through
    the model card's Provenance (a second path), but not once that is removed too."""
    def without(role):
        cut = key(built.roles[role])
        bundle["entry"] = [e for e in bundle["entry"] if key(e["resource"]) != cut]
        return completeness.evaluate(bundle, built.roles, manifests)

    for o in without("prov_training")["outputs"]:
        broken = {s["step"] for s in o["chain"] if s["applicable"] and not s["reachable_via_fhir"]}
        if all(s["applicable"] for s in o["chain"]):
            assert broken == {"Training Provenance"}, o["output"]
        else:  # AI only selected the test: preprocessing was reachable only through training
            assert broken == {"Training Provenance", "Preprocessing and tokenisation specification",
                              "Preprocessing execution (manifest)"}, o["output"]
    for o in without("prov_model_card")["outputs"]:
        broken = {s["step"] for s in o["chain"] if s["applicable"] and not s["reachable_via_fhir"]}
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


@pytest.mark.slow
def test_reproduction_never_rewrites_a_shared_resource(tmp_path):
    """G-26: two full replicates may share a resource id only when its content is identical, so
    publishing one after the other cannot change what the first run's Provenance points at."""
    config = json.loads((reproducibility.REPO_ROOT / "configs" / "demo.json").read_text())
    config["model"].update({"hidden_size": 32, "hidden_ff": 64, "n_encoders": 1, "num_random_features": 16,
                            "num_epochs": 1})
    (tmp_path / "tiny.json").write_text(json.dumps(config))
    result = reproducibility.evaluate(tmp_path / "repro", n_persons=150, seed=5, config=tmp_path / "tiny.json")
    fhir = result["fhir_export"]
    assert fhir["same_ids"] > 0
    assert fhir["differing_resources"] == 0, fhir["differing_paths"]
    assert result["artefacts"]["training:model.pt"]["identical"]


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


@pytest.fixture(scope="module")
def crate(lineage_env, tmp_path_factory):
    from evaluation import rocrate

    return rocrate.export(lineage_env["store"], lineage_env["inference_run_id"], tmp_path_factory.mktemp("crate") / "c")


@pytest.mark.slow
def test_rocrate_is_a_valid_process_run_crate(crate):
    from evaluation import rocrate

    result = rocrate.validate(crate)
    assert result["required"]["valid"], result["required"]["unmet_requirements"]


def test_rocrate_trace_reaches_every_upstream_run(lineage_env, crate):
    from evaluation import rocrate

    report = rocrate.evaluate(lineage_env["store"], lineage_env["inference_run_id"], crate)
    assert set(report["inference"]["runs"]) == {"data-generation", "preprocessing", "training", "inference"}
    assert {"inference", "analysis"} <= set(report["analysis"]["runs"])
    levels = {f["field"]: f["level"] for f in report["inference"]["runs"]["inference"]}
    assert levels["Model checkpoint checksum"] == "structured"  # schema:sha256 on the File
    assert levels["Random seed"] == "convention"  # a PropertyValue named random_seed


def test_every_fhir_rocrate_difference_is_explained(lineage_env, crate):
    from evaluation import rocrate

    for producing in rocrate.compare(lineage_env["store"], lineage_env["inference_run_id"], crate).values():
        for field in producing["fields"]:
            if field["fhir"] != field["rocrate"]:
                assert field["cause"] in ("standard", "mapping", "mixed"), field


def test_pinned_requirement_counts_only_with_name_and_version(tmp_path):
    from evaluation.rocrate import CrateIndex

    index = CrateIndex(tmp_path, [{"@id": "https://pypi.org/project/torch/2.3.0/", "@type": "SoftwareApplication",
                                   "name": "torch", "version": "2.3.0"}])
    assert index.locate("dependencies.all_packages[0]", "torch==2.3.0")[0] == "structured"
    assert index.locate("dependencies.all_packages[1]", "torch==2.4.0")[0] == "absent"
    assert index.locate("dependencies.key_packages.torch", "2.3.0")[0] == "structured"


def test_ig_narrative_requirements_hold(bundle, built):
    """Every automated SHALL/MUST/SHOULD of the IG's requirements page passes for the export."""
    from evaluation.ig_requirements import check

    rows = {r["id"]: r for r in check(bundle, built.roles)}
    assert {k for k, r in rows.items() if r["result"] is False} == set(), rows
    assert {"LABEL", "PROV-PROFILE", "PROV-TARGET", "DEVICE-TYPE", "INPUTS"} <= {k for k, r in rows.items() if r["result"]}


def test_ig_label_check_is_not_circular(bundle, built):
    """Removing a label from an AI output must fail LABEL: the AI-influenced set comes from the lineage."""
    from evaluation.ig_requirements import check

    target = key(built.roles["hypotheses"][0])
    for e in bundle["entry"]:
        if key(e["resource"]) == target:
            e["resource"]["meta"]["security"] = [s for s in e["resource"]["meta"]["security"] if s["code"] != "AIAST"]
    rows = {r["id"]: r for r in check(bundle, built.roles)}
    assert rows["LABEL"]["result"] is False and target in rows["LABEL"]["detail"]
    assert rows["PROV-TARGET"]["result"] is False
