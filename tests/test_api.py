"""REST API tests (FastAPI TestClient) on the session test lineage; HAPI-backed endpoints need `make up`."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from adapters.fhir.bundle import collection, transaction
from adapters.fhir.server import HapiClient
from api.main import create_app

pytestmark = pytest.mark.slow
hapi_up = HapiClient().is_up()


@pytest.fixture(scope="module")
def client(lineage_env, built):
    export = lineage_env["var"] / "fhir" / lineage_env["inference_run_id"]
    export.mkdir(parents=True, exist_ok=True)
    (export / "bundle.json").write_text(json.dumps(collection(built.resources, lineage_env["inference_run_id"])))
    if hapi_up:
        assert HapiClient().transaction(transaction(built.resources)).ok
    with TestClient(create_app(var_root=lineage_env["var"])) as c:
        yield c


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["synthetic_data_only"] is True
    assert body["hapi_fhir"]["reachable"] is hapi_up


def test_model_registry(client, lineage_env):
    models = client.get("/models").json()
    assert len(models) == 1 and models[0]["synthetic_training_data"] is True
    detail = client.get(f"/models/{models[0]['id']}").json()
    assert detail["checkpoint_sha256"] and detail["evaluation"]["mlm_top1_accuracy"] >= 0
    card = client.get(f"/models/{models[0]['id']}/card")
    assert card.status_code == 200 and "## Intended use" in card.text and "SYNTHETIC" in card.text


def test_dataset_registry(client):
    ds = client.get("/datasets").json()
    assert ds[0]["synthetic"] and ds[0]["population_size"] == 120
    manifest = client.get(f"/datasets/{ds[0]['id']}/manifest").json()
    assert manifest["checksum"]["value"] == ds[0]["checksum_sha256"]


def test_runs_and_manifests(client, lineage_env):
    runs = client.get("/runs").json()
    assert {"data-generation", "preprocessing", "training", "evaluation", "inference", "analysis"} <= {r["kind"] for r in runs}
    rid = lineage_env["inference_run_id"]
    assert client.get(f"/runs/{rid}").json()["kind"] == "inference"
    assert client.get(f"/runs/{rid}/manifest").json()["run_id"] == rid


def test_hypotheses(client):
    hs = client.get("/hypotheses").json()
    assert hs and all(h["ai_asserted"] and h["validation_status"].startswith("exploratory") for h in hs)
    ev = client.get(f"/hypotheses/{hs[0]['hypothesis_id']}/evidence").json()
    assert {"model_derived", "source_data"} <= set(ev["supporting_evidence"])
    assert client.get(f"/hypotheses/{hs[0]['hypothesis_id']}").json()["id"] == hs[0]["id"]


def test_outputs_are_ai_asserted(client, built):
    outs = client.get("/outputs").json()
    assert built.roles["embeddings_doc"]["id"] in {o["id"] for o in outs}
    assert all(o["ai_asserted"] for o in outs)


@pytest.mark.parametrize("path", ["/models/nope", "/models/nope/card", "/datasets/nope/manifest", "/runs/nope",
                                  "/runs/nope/manifest", "/outputs/nope", "/hypotheses/nope"])
def test_unknown_ids_are_404(client, path):
    assert client.get(path).status_code == 404


def test_request_validation(client, lineage_env):
    assert client.post("/runs/training", json={"dataset_id": "unknown"}).status_code == 404
    ds = client.get("/datasets").json()[0]["id"]
    bad = client.post("/runs/training", json={"dataset_id": ds, "config": {"model": {"hidden_size": "big"}}})
    assert bad.status_code == 422
    model = client.get("/models").json()[0]["id"]
    assert client.post("/runs/inference", json={"model_id": model, "export": False, "publish": True}).status_code == 422
    assert client.post("/runs/training", json={}).status_code == 422


@pytest.mark.skipif(not hapi_up, reason="HAPI not running")
def test_output_fhir_provenance_and_graph_from_hapi(client, built):
    emb = built.roles["embeddings_doc"]["id"]
    assert client.get(f"/outputs/{emb}/fhir").json()["id"] == emb
    prov = client.get(f"/outputs/{emb}/provenance").json()
    assert built.roles["prov_inference"]["id"] in {p["id"] for p in prov["direct"]}
    lineage = {p["id"] for p in prov["lineage"]}
    assert {built.roles[k]["id"] for k in ("prov_inference", "prov_training", "prov_preprocessing", "prov_data_generation")} <= lineage
    graph = client.get(f"/outputs/{emb}/graph").json()
    assert f"Device/{built.roles['model']['id']}" in graph["trace"]
    assert graph["source"].startswith("HAPI FHIR traversal")


@pytest.mark.skipif(not hapi_up, reason="HAPI not running")
def test_fhir_inspector(client, built):
    emb = built.roles["embeddings_doc"]["id"]
    body = client.get(f"/fhir/DocumentReference/{emb}").json()
    assert body["ai_asserted"] is True
    assert {"AI asserted", "synthetic test data"} <= {lb["meaning"] for lb in body["security_labels"]}
    assert body["profiles"] and body["references"]
    assert body["validation"]["L2_application_rules"]["violations"] == []
    assert body["validation"]["L1_hl7_validator"]["executed"] is False  # this export was not validated


def _wait(client, job_id, timeout=600):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/runs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(1)
    raise TimeoutError(job_id)


def test_background_training_and_inference_jobs(client):
    ds = client.get("/datasets").json()[0]["id"]
    tiny = {"seed": 5, "preprocessing": {"max_length": 64},
            "model": {"hidden_size": 32, "hidden_ff": 64, "n_encoders": 1, "n_heads": 4, "n_local": 2,
                      "num_random_features": 16, "batch_size": 16, "num_epochs": 1}}
    resp = client.post("/runs/training", json={"dataset_id": ds, "config": tiny})
    assert resp.status_code == 202 and resp.json()["status"] in ("queued", "running")
    job = _wait(client, resp.json()["id"])
    assert job["status"] == "succeeded", job["details"]
    assert len(job["details"]["run_ids"]) == 2  # training + evaluation manifests
    new_model = job["details"]["run_ids"][0]
    assert client.get(f"/models/{new_model}").status_code == 200
    version = client.get(f"/models/{new_model}").json()["version"]
    assert job["model_version"] == version  # a job row names the model it trained

    inf = client.post("/runs/inference", json={"model_id": new_model, "export": False})
    job = _wait(client, inf.json()["id"])
    assert job["status"] == "succeeded", job["details"]
    kinds = {client.get(f"/runs/{r}").json()["kind"] for r in job["details"]["run_ids"]}
    assert kinds == {"inference", "analysis"}
    assert job["model_version"] == version
    assert next(r for r in client.get("/runs").json() if r["id"] == job["id"])["model_version"] == version
