"""FastAPI research service (spec §11). Local only; not a FHIR server (FHIR is delegated to HAPI).

Run: uvicorn api.main:create_app --factory --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from adapters.fhir.server import HapiClient
from adapters.life2vec.pipeline import PipelineConfig
from provenance.environment import REPO_ROOT

from .fhir_service import FhirService, HapiUnavailable, labels, validation_for
from .jobs import JobRunner
from .registry import Registry

SYNTHETIC_NOTICE = "SYNTHETIC research prototype: no real persons, registry data or production model weights."


# --- schemas ----------------------------------------------------------------------------------

class Schema(BaseModel):
    # fields such as model_id / model_version are domain names, not pydantic internals
    model_config = ConfigDict(protected_namespaces=())


class Health(Schema):
    status: Literal["ok"]
    synthetic_data_only: bool = True
    notice: str = SYNTHETIC_NOTICE
    hapi_fhir: dict
    manifests: int
    jobs_running: int


class ModelSummary(Schema):
    id: str
    name: str
    version: str
    checkpoint_sha256: str
    trained_at: str
    dataset: dict
    intended_use: str
    evaluation: dict | None
    synthetic_training_data: bool


class ModelDetail(ModelSummary):
    architecture: str
    n_parameters: int
    hparams: dict
    training_metrics: dict
    evaluation_run_id: str | None
    fhir_device_id: str
    model_dir: str


class DatasetSummary(Schema):
    id: str
    version: str
    schema_version: str
    checksum_sha256: str
    population_size: int
    synthetic: bool
    source_categories: dict
    generated_at: str
    data_generation_run_id: str


class RunSummary(Schema):
    id: str
    record: Literal["execution-manifest", "job"]
    kind: str
    status: str
    started_at: str | None
    ended_at: str | None
    model_version: str | None = None
    dataset_id: str | None = None
    details: dict = Field(default_factory=dict)


class TrainingRequest(Schema):
    dataset_id: str
    config: dict = Field(default_factory=dict, description="PipelineConfig overrides (validated)")
    evaluate: bool = True


class InferenceRequest(Schema):
    model_id: str
    dataset_id: str | None = Field(None, description="defaults to the model's training dataset")
    analyse: bool = Field(True, description="run the hypothesis engine on the embeddings")
    export: bool = Field(True, description="export and validate FHIR resources (needs Docker)")
    publish: bool = Field(False, description="publish to HAPI after validation passes")


class OutputSummary(Schema):
    id: str
    resourceType: str
    label: str
    status: str | None
    profile: str | None
    export: str
    ai_asserted: bool


class HypothesisSummary(Schema):
    hypothesis_id: str
    id: str
    statement: str
    validation_status: str
    model_signal_significant: bool
    source_data_supports: bool
    ground_truth_check: str
    effect_size: dict
    uncertainty: dict
    model_version: str
    fhir_observation_id: str
    ai_asserted: bool


# --- app ----------------------------------------------------------------------------------------

def create_app(var_root: Path | None = None, hapi: HapiClient | None = None) -> FastAPI:
    var = (var_root or Path(os.environ.get("L2VF_VAR", REPO_ROOT / "var"))).resolve()
    reg = Registry(var)
    jobs = JobRunner(var)
    fhir = FhirService(hapi)
    app = FastAPI(title="life2vec-fhir research API", version="0.1.0",
                  description=SYNTHETIC_NOTICE + " FHIR storage and retrieval are delegated to HAPI FHIR.")
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.exception_handler(HapiUnavailable)
    def _hapi_down(_, exc: HapiUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    def registry() -> Registry:
        return reg.refresh()

    def not_found(what: str, ident: str):
        raise HTTPException(404, f"{what} '{ident}' not found")

    @app.get("/health", response_model=Health)
    def health():
        up = fhir.client.is_up()
        return Health(status="ok", hapi_fhir={"base": fhir.client.base, "reachable": up},
                      manifests=len(registry().runs()), jobs_running=sum(j["status"] == "running" for j in jobs.all()))

    # models
    @app.get("/models", response_model=list[ModelSummary])
    def list_models():
        return registry().models()

    @app.get("/models/{model_id}", response_model=ModelDetail)
    def get_model(model_id: str):
        return registry().model(model_id) or not_found("model", model_id)

    @app.get("/models/{model_id}/card", response_class=PlainTextResponse)
    def get_model_card(model_id: str):
        return registry().model_card(model_id) or not_found("model", model_id)

    # datasets
    @app.get("/datasets", response_model=list[DatasetSummary])
    def list_datasets():
        return registry().datasets()

    @app.get("/datasets/{dataset_id}/manifest")
    def get_dataset_manifest(dataset_id: str):
        d = registry().dataset(dataset_id)
        return d["manifest"] if d else not_found("dataset", dataset_id)

    # runs and jobs
    def _run_summary(m) -> RunSummary:
        return RunSummary(id=m.run_id, record="execution-manifest", kind=m.kind, status=m.status,
                          started_at=m.started_at, ended_at=m.ended_at,
                          model_version=m.model.version if m.model else None, dataset_id=m.dataset.dataset_id,
                          details={"task": m.task_definition, "metrics": m.metrics})

    def _job_summary(j) -> RunSummary:
        # A job has no manifest of its own: take the model from the runs it produced, else from its request
        runs = [m for m in map(registry().run, j["run_ids"] or []) if m and m.model]
        model_version = runs[0].model.version if runs else None
        if model_version is None and (model_id := (j["request"] or {}).get("model_id")):
            model_version = (registry().model(model_id) or {}).get("version")
        return RunSummary(id=j["id"], record="job", kind=j["kind"], status=j["status"], started_at=j["started_at"],
                          ended_at=j["ended_at"], model_version=model_version,
                          details={k: j[k] for k in ("request", "steps", "run_ids", "error")})

    @app.get("/runs", response_model=list[RunSummary])
    def list_runs():
        return [_job_summary(j) for j in jobs.all()] + [_run_summary(m) for m in reversed(registry().runs())]

    @app.post("/runs/training", response_model=RunSummary, status_code=202)
    def start_training(req: TrainingRequest):
        d = registry().dataset(req.dataset_id) or not_found("dataset", req.dataset_id)
        try:
            cfg = PipelineConfig.model_validate(req.config)
        except ValidationError as exc:
            raise HTTPException(422, json.loads(exc.json()))
        cfg_path = var / "jobs" / "configs" / f"{hashlib.sha256(cfg.model_dump_json().encode()).hexdigest()[:16]}.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(cfg.model_dump_json(indent=2))
        argv = ["-m", "adapters.life2vec", "train", "--dataset", d["directory"], "--config", str(cfg_path), "--var", str(var)]
        if req.evaluate:
            argv.append("--evaluate")
        return _job_summary(jobs.submit("training", req.model_dump(), [("train" + ("+evaluate" if req.evaluate else ""), argv)]))

    @app.post("/runs/inference", response_model=RunSummary, status_code=202)
    def start_inference(req: InferenceRequest):
        m = registry().model(req.model_id) or not_found("model", req.model_id)
        d = registry().dataset(req.dataset_id or m["dataset"]["dataset_id"]) or not_found("dataset", str(req.dataset_id))
        if req.publish and not req.export:
            raise HTTPException(422, "publish requires export")
        v = ["--var", str(var)]
        steps = [("embed", ["-m", "adapters.life2vec", "embed", "--dataset", d["directory"], "--model", m["model_dir"], *v])]
        if req.analyse:
            steps.append(("hypotheses", ["-m", "hypotheses", *v]))
        if req.export:
            steps += [("export", ["-m", "provenance", "export", *v]), ("validate", ["-m", "provenance", "validate", *v])]
        if req.publish:
            steps += [("publish", ["-m", "provenance", "publish", *v]), ("fetch", ["-m", "provenance", "fetch", *v])]
        return _job_summary(jobs.submit("inference", req.model_dump(), steps))

    @app.get("/runs/{run_id}", response_model=RunSummary)
    def get_run(run_id: str):
        if j := jobs.get(run_id):
            return _job_summary(j)
        m = registry().run(run_id)
        return _run_summary(m) if m else not_found("run", run_id)

    @app.get("/runs/{run_id}/manifest")
    def get_run_manifest(run_id: str):
        reg_ = registry()
        if reg_.run(run_id) is None:
            not_found("run", run_id)
        return json.loads(reg_.store.path(run_id).read_text())

    # outputs (AI-asserted FHIR resources)
    def _output(output_id: str) -> dict:
        return next((o for o in registry().outputs() if o["id"] == output_id), None) or not_found("output", output_id)

    @app.get("/outputs", response_model=list[OutputSummary])
    def list_outputs():
        return registry().outputs()

    @app.get("/outputs/{output_id}", response_model=OutputSummary)
    def get_output(output_id: str):
        return _output(output_id)

    @app.get("/outputs/{output_id}/fhir")
    def get_output_fhir(output_id: str):
        o = _output(output_id)
        return fhir.read(f"{o['resourceType']}/{o['id']}") or not_found("FHIR resource (in HAPI)", output_id)

    @app.get("/outputs/{output_id}/provenance")
    def get_output_provenance(output_id: str):
        o = _output(output_id)
        ref = f"{o['resourceType']}/{o['id']}"
        g = fhir.graph(ref)
        trace = set(g["trace"])
        bundle = fhir.lineage_bundle(ref)
        chain = [e["resource"] for e in bundle["entry"]
                 if e["resource"]["resourceType"] == "Provenance" and f"Provenance/{e['resource']['id']}" in trace]
        return {"output": ref, "direct": fhir.provenance_for(ref), "lineage": chain}

    @app.get("/outputs/{output_id}/graph")
    def get_output_graph(output_id: str):
        o = _output(output_id)
        return fhir.graph(f"{o['resourceType']}/{o['id']}")

    # hypotheses
    def _hypothesis(hid: str) -> dict:
        return next((h for h in registry().hypotheses() if h["hypothesis_id"] == hid), None) or not_found("hypothesis", hid)

    @app.get("/hypotheses", response_model=list[HypothesisSummary])
    def list_hypotheses():
        return registry().hypotheses()

    @app.get("/hypotheses/{hypothesis_id}")
    def get_hypothesis(hypothesis_id: str):
        return _hypothesis(hypothesis_id)

    @app.get("/hypotheses/{hypothesis_id}/evidence")
    def get_hypothesis_evidence(hypothesis_id: str):
        h = _hypothesis(hypothesis_id)
        return {"hypothesis_id": hypothesis_id, "validation_status": h["validation_status"],
                "supporting_evidence": h["supporting_evidence"], "known_confounders": h["known_confounders"],
                "multiple_testing": h["multiple_testing"], "ground_truth_check": h["ground_truth_check"],
                "analysis": registry().evidence(h["analysis_run_id"])}

    # FHIR inspector
    @app.get("/fhir-resources")
    def list_fhir_resources():
        exports = registry().exports()
        if not exports:
            return []
        bundle = json.loads(exports[-1].read_text())
        return [{"ref": f"{e['resource']['resourceType']}/{e['resource']['id']}",
                 "resourceType": e["resource"]["resourceType"], "id": e["resource"]["id"],
                 "label": _short(e["resource"]),
                 "ai_asserted": any(s["code"] == "AIAST" for s in e["resource"].get("meta", {}).get("security", []))}
                for e in bundle["entry"]]

    @app.get("/fhir/{resource_type}/{resource_id}")
    def inspect(resource_type: str, resource_id: str):
        ref = f"{resource_type}/{resource_id}"
        resource = fhir.read(ref) or not_found("FHIR resource (in HAPI)", ref)
        export = registry().export_containing(ref)
        return {"ref": ref, "resourceType": resource_type, "id": resource_id,
                "profiles": resource.get("meta", {}).get("profile", []), "security_labels": labels(resource),
                "ai_asserted": any(lb["meaning"] == "AI asserted" for lb in labels(resource)),
                "references": sorted(set(_refs(resource))),
                "referenced_by_provenance": [f"Provenance/{p['id']}" for p in fhir.provenance_for(ref)],
                "validation": validation_for(ref, export, registry().store), "resource": resource,
                "source": f"HAPI FHIR {fhir.client.base}"}

    dist = REPO_ROOT / "frontend" / "dist"
    if dist.exists():
        app.mount("/ui", StaticFiles(directory=dist, html=True), name="ui")
    return app


def _refs(obj) -> list[str]:
    from .fhir_service import _references

    return _references(obj)


def _short(r: dict) -> str:
    from .registry import _label

    if r["resourceType"] in ("Device",):
        return next((n["name"] for n in r.get("deviceName", [])), "Device")
    if r["resourceType"] == "Provenance":
        return r.get("activity", {}).get("text", "Provenance")
    if r["resourceType"] in ("Group", "ResearchStudy"):
        return r.get("name") or r.get("title") or r["resourceType"]
    return _label(r)

