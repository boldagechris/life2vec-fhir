"""FHIR mapping, reference integrity, provenance completeness and L2 negative tests."""

import base64
import json

import pytest

from adapters.fhir import terminology as t
from adapters.fhir.bundle import transaction
from negative_cases import CASES, variant
from provenance.checks import check_bundle
from provenance.graph import build_graph, key, trace_back
from provenance.lineage import build, resolve
from provenance.manifest import ExecutionManifest, ManifestStore

pytestmark = pytest.mark.slow


def labels(res):
    return {(s["system"], s["code"]) for s in res["meta"]["security"]}


AIAST = (t.CS_OBSERVATION_VALUE, "AIAST")
HTEST = (t.CS_ACT_REASON, "HTEST")


def test_ai_device_follows_profile(built):
    d = built.roles["model"]
    assert d["meta"]["profile"] == [t.PROFILE_AI_DEVICE]
    assert d["type"]["coding"] == [{"system": t.CS_AI_DEVICE_TYPE, "code": "Artificial-Intelligence"}]
    kinds = {e["valueCodeableConcept"]["coding"][0]["code"] for e in d["extension"] if e["url"] == t.EXT_AI_KIND}
    assert {"Foundation-Models", "Deterministic-AI"} <= kinds
    card_refs = [e["valueReference"]["reference"] for e in d["extension"] if e["url"] == t.EXT_MODEL_CARD]
    assert card_refs == [key(built.roles["model_card"])]
    assert {"system": t.SYS_SHA256, "value": built.roles["model"]["identifier"][1]["value"]} in d["identifier"]


def test_distinct_checkpoints_give_distinct_devices(built):
    from adapters.fhir.resources import rid

    assert built.roles["model"]["id"] == rid("model", built.roles["model"]["identifier"][1]["value"])
    assert rid("model", "a" * 64) != rid("model", "b" * 64)


def test_research_study_is_scoped_to_its_dataset(built):
    from adapters.fhir.resources import rid

    study, cohort = built.roles["study"], built.roles["cohort"]
    dataset_id = cohort["identifier"][0]["value"]
    assert study["id"] == rid("study", dataset_id) != rid("study", "another-dataset")
    assert study["enrollment"] == [{"reference": key(cohort)}]


def test_model_card_is_markdown_with_required_sections(built):
    card = built.roles["model_card"]
    assert card["meta"]["profile"] == [t.PROFILE_AI_MODELCARD]
    assert card["type"]["coding"][0]["code"] == "AIModelCard"
    assert card["category"][0]["coding"][0]["code"] == "AIModelCardMarkdownFormat"
    att = card["content"][0]["attachment"]
    assert att["contentType"] == "text/markdown"
    md = base64.b64decode(att["data"]).decode()
    for section in ["## Intended use", "## Out-of-scope", "## Training data", "## Evaluation", "## Limitations",
                    "## Bias considerations", "## Model details", "## Version information", "SYNTHETIC"]:
        assert section in md, section


def test_ai_outputs_claim_experimental_profile(built):
    from adapters.fhir.experimental_profiles import profile_url

    assert built.roles["embeddings_doc"]["meta"]["profile"] == [profile_url("DocumentReference")]
    for role in ("dataset_doc", "training_manifest"):
        assert "profile" not in built.roles[role]["meta"], role


def test_experimental_profile_makes_aiast_mandatory_and_must_support():
    from adapters.fhir.experimental_profiles import structure_definition

    for rt in ("DocumentReference", "Observation", "RiskAssessment"):
        sd = structure_definition(rt)
        assert sd["experimental"] is True and sd["status"] == "draft" and "NOT an HL7" in sd["description"]
        sl = next(e for e in sd["differential"]["element"] if e.get("sliceName") == "AIAST")
        assert (sl["min"], sl["max"], sl["mustSupport"]) == (1, "1", True)


def test_labels(built):
    for res in built.resources:
        assert HTEST in labels(res), key(res)
    assert AIAST in labels(built.roles["embeddings_doc"])
    # documentation, manifests and the model itself are not AI-asserted data
    for role in ("model", "model_card", "dataset_doc", "training_manifest", "inference_manifest"):
        assert AIAST not in labels(built.roles[role]), role


def test_inference_provenance_uses_ai_profile(built):
    p = built.roles["prov_inference"]
    assert p["meta"]["profile"] == [t.PROFILE_AI_PROVENANCE]
    assert p["reason"][0]["coding"][0]["code"] == "AIAST"
    ai_agent = p["agent"][0]
    assert ai_agent["who"] == {"reference": key(built.roles["model"])}
    assert ai_agent["role"][0]["coding"][0]["code"] == "Artificial-Intelligence"
    assert {"role": "derivation", "what": {"reference": key(built.roles["model_card"])}} in p["entity"]
    assert p["target"] == [{"reference": key(built.roles["embeddings_doc"])}]


def test_training_and_source_provenance_are_separate_and_not_ai_profiled(built):
    for role in ("prov_training", "prov_preprocessing", "prov_data_generation"):
        p = built.roles[role]
        assert "profile" not in p["meta"], role
        assert all(r["coding"][0]["code"] != "AIAST" for r in p["reason"])
    assert built.roles["prov_training"]["target"] == [{"reference": key(built.roles["model"])}]
    assert built.roles["prov_data_generation"]["target"] == [{"reference": key(built.roles["dataset_doc"])}]


def test_manifest_documents_embed_exact_immutable_bytes(built, lineage_env):
    store = lineage_env["store"]
    doc = built.roles["inference_manifest"]
    data = base64.b64decode(doc["content"][0]["attachment"]["data"])
    run_id = lineage_env["inference_run_id"]
    assert data == store.path(run_id).read_bytes()
    assert {"system": t.SYS_SHA256, "value": store.sha256(run_id)} in doc["identifier"]


def test_manifest_store_is_write_once(lineage_env):
    store = lineage_env["store"]
    m = store.read(lineage_env["inference_run_id"])
    with pytest.raises(FileExistsError):
        store.write(m)


def test_manifest_records_all_required_fields(lineage_env):
    m = lineage_env["store"].read(lineage_env["inference_run_id"])
    for field in ["run_id", "started_at", "ended_at", "model", "code", "dataset", "preprocessing_version",
                  "token_vocabulary", "inputs", "task_definition", "parameters", "random_seed", "dependencies",
                  "environment", "outputs", "output_checksums", "human_involvement", "limitations"]:
        assert getattr(m, field) not in (None, "", {}), field
    assert m.model.checkpoint_sha256 and m.dataset.checksum_sha256
    assert "not proof" in m.integrity_note or "do not prove" in m.integrity_note


def test_lineage_resolution_is_deterministic(lineage_env, built):
    again = build(resolve(lineage_env["store"], lineage_env["inference_run_id"]), lineage_env["store"])
    assert [r["id"] for r in again.resources] == [r["id"] for r in built.resources]


def test_graph_traces_output_back_to_data_generation(built, bundle):
    graph = build_graph(bundle)
    path = trace_back(graph, key(built.roles["embeddings_doc"]))
    for role in ["prov_inference", "model", "model_card", "prov_training", "training_manifest",
                 "preprocessing_doc", "prov_preprocessing", "dataset_doc", "prov_data_generation",
                 "data_generation_manifest"]:
        assert key(built.roles[role]) in path, role
    assert any(e["origin"] == "manifest" for e in graph["edges"])
    json.dumps(graph)  # exportable


def test_valid_bundle_passes_l2(bundle, lineage_env):
    result = check_bundle(bundle, lineage_env["store"])
    assert result["violations"] == []


def test_transaction_bundle_uses_put_with_client_ids(built):
    tx = transaction(built.resources)
    assert tx["type"] == "transaction"
    assert all(e["request"] == {"method": "PUT", "url": f"{e['resource']['resourceType']}/{e['resource']['id']}"}
               for e in tx["entry"])


EXPECTED_L2 = {
    "missing_aiast": {"L2-AIAST-TARGET"},
    "missing_aiast_and_profile_claim": {"L2-AIAST-TARGET", "L2-AIAST-PROFILE"},
    "missing_model_reference": {"L2-AI-AGENT"},
    "unresolvable_provenance_target": {"L2-REF", "L2-AIAST-TARGET"},
    "incorrect_profile_url": {"L2-PROFILE"},
    "missing_execution_metadata": {"L2-MANIFEST"},
    "invalid_resource_type": {"L2-TYPE"},
    "tampered_manifest_checksum": {"L2-MANIFEST"},
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_negative_case_detected_by_l2(bundle, case):
    rules = {v["rule"] for v in check_bundle(variant(bundle, case))["violations"]}
    assert EXPECTED_L2[case] <= rules, rules


def test_incomplete_manifest_is_rejected_by_schema(lineage_env):
    data = json.loads(lineage_env["store"].path(lineage_env["inference_run_id"]).read_text())
    del data["random_seed"]
    with pytest.raises(ValueError):
        ExecutionManifest.model_validate(data)


def test_tampered_manifest_store_detected(lineage_env, built, bundle, tmp_path):
    store = ManifestStore(tmp_path)
    src = lineage_env["store"].path(lineage_env["inference_run_id"])
    (tmp_path / src.name).write_text(src.read_text().replace('"human_involvement": "none"', '"human_involvement": "x"'))
    rules = {v["rule"] for v in check_bundle(bundle, store)["violations"]}
    assert "L2-MANIFEST" in rules
