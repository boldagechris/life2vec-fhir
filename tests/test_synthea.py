"""Synthea as a clinical data source (Phase 7): reproducible conversion, code systems, patient-level
FHIR outputs whose Provenance cites the exact input resources, and the input-aware L2-REF rule.

Needs Docker and the pinned Synthea jar in var/cache/synthea (run `make synthea` once).
"""

import csv
import json
import shutil
import subprocess

import pytest

from adapters.fhir import terminology as t
from adapters.fhir.bundle import collection
from adapters.fhir.experimental_profiles import profile_url
from data.synthea.convert import SYSTEM_TAGS, _first_code, convert
from data.synthea.runner import SyntheaConfig, run
from provenance.checks import check_bundle
from provenance.environment import REPO_ROOT
from provenance.graph import key

JAR_CACHE = REPO_ROOT / "var" / "cache" / "synthea"
docker_ok = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
pytestmark = [pytest.mark.slow, pytest.mark.docker,
              pytest.mark.skipif(not docker_ok, reason="Docker daemon not available"),
              pytest.mark.skipif(not any(JAR_CACHE.glob("synthea-with-dependencies-*.jar")),
                                 reason="Synthea jar not cached; run `make synthea` once")]

CFG = SyntheaConfig(n_persons=40, seed=7, clinician_seed=7)
TINY = {"seed": 1, "preprocessing": {"corpus_name": "synthea", "reference_date": "2014-01-01",
                                     "threshold": "2024-01-01", "max_length": 128, "year_range": [1920, 2026]},
        "model": {"hidden_size": 32, "hidden_ff": 64, "n_encoders": 1, "n_heads": 4, "n_local": 2,
                  "num_random_features": 16, "batch_size": 16, "num_epochs": 1}}


@pytest.fixture(scope="module")
def synthea_env(tmp_path_factory):
    """Tiny Synthea run -> dataset -> train -> embed -> patient risk, with manifests."""
    from adapters.life2vec.pipeline import PipelineConfig, embed, prepare, train
    from data.synthea.__main__ import data_generation_manifest
    from hypotheses.patient_risk import run as run_risk
    from provenance.manifest import ManifestStore

    var = tmp_path_factory.mktemp("synthea")
    store = ManifestStore(var / "manifests")
    raw = var / "raw"
    console = run(CFG, raw, cache=JAR_CACHE)
    ds_dir = var / "datasets" / CFG.dataset_id
    manifest = convert(raw, ds_dir, CFG)
    store.write(data_generation_manifest(CFG, manifest, manifest["generated_at"], ds_dir, console))
    prepared = prepare(ds_dir, PipelineConfig.model_validate(TINY), var_root=var)
    store.write_if_absent(prepared.manifest)
    model_dir, training = train(prepared, out_root=var / "models")
    store.write(training)
    _, inference = embed(prepared, model_dir, out_root=var / "outputs")
    store.write(inference)
    analysis_dir, analysis = run_risk(store, inference.run_id, out_root=var / "analyses")
    store.write(analysis)
    return {"var": var, "raw": raw, "dataset": ds_dir, "manifest": manifest, "store": store,
            "inference": inference, "analysis_dir": analysis_dir}


@pytest.fixture(scope="module")
def synthea_built(synthea_env):
    from provenance.lineage import build, resolve

    return build(resolve(synthea_env["store"], synthea_env["inference"].run_id), synthea_env["store"])


def _rows(path):
    return list(csv.DictReader(path.open()))


def test_conversion_is_deterministic(synthea_env, tmp_path):
    again = convert(synthea_env["raw"], tmp_path / "again", CFG)
    assert again["checksum"]["value"] == synthea_env["manifest"]["checksum"]["value"]


def test_every_event_points_at_a_resource_in_its_patients_bundle(synthea_env):
    ds = synthea_env["dataset"]
    persons = _rows(ds / "person_map.csv")
    assert len(persons) == synthea_env["manifest"]["population_size"] == len(list((ds / "fhir").glob("*-*.json")))
    bundle_ids = {}
    for p in persons:
        bundle = json.loads((ds / "fhir" / f"{p['SYNTHEA_ID']}.json").read_text())
        bundle_ids[p["USER_ID"]] = {f"{e['resource']['resourceType']}/{e['resource']['id']}" for e in bundle["entry"]}
    for table in ("encounters", "conditions", "medications", "procedures", "immunizations"):
        for row in _rows(ds / f"{table}.csv"):
            assert row["RESOURCE_ID"] in bundle_ids[row["USER_ID"]], (table, row)


def test_codes_carry_their_system():
    tags = {f"{tag}_" for tag in SYSTEM_TAGS.values()}
    assert _first_code({"coding": [{"system": "http://snomed.info/sct", "code": "44054006"}]}) == "SCT_44054006"
    with pytest.raises(ValueError, match="unexpected code system"):
        _first_code({"coding": [{"system": "http://loinc.org", "code": "1234-5"}]})
    assert tags  # every tag is a fixed prefix, so the upstream vocabulary sort never mixes str and int


def test_unknown_dataset_schema_has_no_token_sources(tmp_path):
    from adapters.life2vec.components import sources_for

    with pytest.raises(ValueError, match="no token sources"):
        sources_for("synthetic-other/1", tmp_path)


def test_patient_outputs_cite_exactly_the_inputs_the_model_read(synthea_env, synthea_built):
    ds, roles = synthea_env["dataset"], synthea_built.roles
    patients = {f"Patient/{p['SYNTHEA_ID']}": p["USER_ID"] for p in _rows(ds / "person_map.csv")}
    before = {}
    for table in ("encounters", "conditions", "medications", "procedures", "immunizations"):
        for row in _rows(ds / f"{table}.csv"):
            if row["RECORD_DATE"] < "2024-01-01":
                before.setdefault(row["USER_ID"], set()).add(row["RESOURCE_ID"])
    provs = {p["target"][0]["reference"]: p for p in synthea_built.resources
             if p["resourceType"] == "Provenance" and p["activity"]["text"].startswith("AI inference: patient-level")}
    assert roles["patient_risks"]
    for ra in roles["patient_risks"]:
        assert ra["subject"]["reference"] in patients
        assert any(s["code"] == "AIAST" for s in ra["meta"]["security"])
        assert ra["meta"]["profile"] == [profile_url("RiskAssessment")]
        assert "observed" not in json.dumps(ra["prediction"]).lower()  # no outcome leaks into the output
        prov = provs[key(ra)]
        assert t.PROFILE_AI_PROVENANCE in prov["meta"]["profile"]
        cited = {e["what"]["reference"] for e in prov["entity"]} - {key(roles[k]) for k in
                                                                    ("model_card", "embeddings_doc", "analysis_manifest")}
        assert cited == before.get(patients[ra["subject"]["reference"]], set())


def test_l2_accepts_only_listed_inputs(synthea_env, synthea_built):
    bundle = json.loads(json.dumps(collection(synthea_built.resources, "synthea")))
    assert check_bundle(bundle, synthea_env["store"])["passed"]
    ra = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "RiskAssessment")
    ra["subject"] = {"reference": "Patient/not-in-the-dataset"}
    rules = {v["rule"] for v in check_bundle(bundle, synthea_env["store"])["violations"]}
    assert "L2-REF" in rules
    assert not check_bundle(bundle, None)["passed"]  # without the manifest store no input can be verified


def test_l2_rejects_a_modified_dataset(synthea_env, synthea_built, tmp_path):
    from data.synthetic.generator import verify

    copy = tmp_path / "ds"
    shutil.copytree(synthea_env["dataset"], copy)
    with (copy / "conditions.csv").open("a") as f:
        f.write("1,2020-01-01,SCT_1,Condition/forged\n")
    with pytest.raises(ValueError, match="checksum"):
        verify(copy)


def test_use_case_4_inputs_lead_to_outputs_on_hapi(synthea_env, synthea_built):
    """IG use case 4: from a (problematic) input record to every AI output derived from it."""
    from adapters.fhir.bundle import transaction
    from adapters.fhir.server import HapiClient
    from data.synthea.load import load

    client = HapiClient()
    if not client.is_up():
        pytest.skip(f"HAPI not reachable at {client.base}")
    load(synthea_env["dataset"], client)
    resp = client.transaction(transaction(synthea_built.resources))
    assert resp.ok, json.dumps(resp.issues())[:2000]

    ra = synthea_built.roles["patient_risks"][0]
    prov = next(p for p in synthea_built.resources if p["resourceType"] == "Provenance"
                and p["target"][0]["reference"] == key(ra))
    condition = next(e["what"]["reference"] for e in prov["entity"] if e["what"]["reference"].startswith("Condition/"))
    found = {key(p) for p in client.search("Provenance", entity=condition)}
    assert key(prov) in found
    assert key(ra) in {key(r) for r in client.search("RiskAssessment", subject=ra["subject"]["reference"])}
    stored = client.read("Condition", condition.split("/")[1]).body
    assert any(s["code"] == "HTEST" for s in stored["meta"]["security"])  # inputs labelled synthetic on load
