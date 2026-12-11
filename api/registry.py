"""Read-only view of the workspace: models, datasets, runs, analyses and FHIR exports.

All information comes from execution manifests and the files they reference; nothing is
inferred that a manifest does not record.
"""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

from adapters.fhir import terminology as t
from provenance.environment import REPO_ROOT
from provenance.manifest import ExecutionManifest, ManifestStore


def resolve_path(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() else REPO_ROOT / p


class Registry:
    def __init__(self, var_root: Path):
        self.var = var_root.resolve()
        self.store = ManifestStore(self.var / "manifests")

    @cached_property
    def _manifests(self) -> list[ExecutionManifest]:
        return self.store.all()

    def refresh(self) -> "Registry":
        self.__dict__.pop("_manifests", None)
        return self

    def runs(self, kind: str | None = None) -> list[ExecutionManifest]:
        return [m for m in self._manifests if kind is None or m.kind == kind]

    def run(self, run_id: str) -> ExecutionManifest | None:
        return next((m for m in self._manifests if m.run_id == run_id), None)

    # --- models (one per training run) --------------------------------------------------------
    def models(self) -> list[dict]:
        return [self.model(m.run_id) for m in self.runs("training")]

    def model(self, model_id: str) -> dict | None:
        training = self.run(model_id)
        if training is None or training.kind != "training":
            return None
        info = training.outputs["model_info"]
        evaluations = [m for m in self.runs("evaluation") if m.model.checkpoint_sha256 == info["checkpoint_sha256"]]
        return {
            "id": model_id, "name": info["name"], "version": info["version"], "architecture": info["architecture"],
            "checkpoint_sha256": info["checkpoint_sha256"], "n_parameters": info["n_parameters"],
            "hparams": info["hparams"], "trained_at": training.ended_at, "dataset": training.dataset.model_dump(),
            "model_dir": str(resolve_path(training.outputs["model_dir"])),
            "intended_use": "Methodological research on AI provenance and transparency; synthetic data only. "
                            "Not for decisions about real persons.",
            "training_metrics": training.metrics,
            "evaluation": evaluations[-1].metrics if evaluations else None,
            "evaluation_run_id": evaluations[-1].run_id if evaluations else None,
            "fhir_device_id": _rid("model", info["checkpoint_sha256"]),
            "synthetic_training_data": training.dataset.synthetic,
        }

    def model_card(self, model_id: str) -> str | None:
        from models.model_card import render

        training = self.run(model_id)
        if training is None or training.kind != "training":
            return None
        evals = [m for m in self.runs("evaluation") if m.model.checkpoint_sha256 == training.model.checkpoint_sha256]
        prep = self.run(training.inputs["preprocessing_run_id"])
        dataset = self.dataset(training.dataset.dataset_id)
        return render(training, evals[-1] if evals else None, prep, dataset["manifest"])

    # --- datasets -------------------------------------------------------------------------------
    def datasets(self) -> list[dict]:
        seen = {}
        for m in self.runs("data-generation"):
            seen[m.dataset.dataset_id] = m
        return [self.dataset(i) for i in seen]

    def dataset(self, dataset_id: str) -> dict | None:
        gens = [m for m in self.runs("data-generation") if m.dataset.dataset_id == dataset_id]
        if not gens:
            return None
        gen = gens[-1]
        directory = resolve_path(gen.outputs["dataset_dir"])
        manifest = json.loads((directory / "manifest.json").read_text())
        return {"id": dataset_id, "version": manifest["version"], "schema_version": manifest["schema_version"],
                "checksum_sha256": manifest["checksum"]["value"], "population_size": manifest["population_size"],
                "synthetic": manifest["synthetic"], "source_categories": manifest["source_categories"],
                "generated_at": manifest["generated_at"], "data_generation_run_id": gen.run_id,
                "directory": str(directory), "manifest": manifest}

    # --- analyses and hypotheses ----------------------------------------------------------------
    def hypotheses(self) -> list[dict]:
        out = []
        for a in self.runs("analysis"):
            path = resolve_path(a.outputs["output_dir"]) / "hypotheses.json"
            if not path.exists():
                continue
            for h in json.loads(path.read_text()):
                out.append({**h, "hypothesis_id": f"{a.run_id}.{h['id']}",
                            "fhir_observation_id": _rid("obs", f"{a.run_id}/{h['id']}"),
                            "ai_asserted": True})
        return out

    def evidence(self, analysis_run_id: str) -> dict | None:
        a = self.run(analysis_run_id)
        if a is None or a.kind != "analysis":
            return None
        return json.loads((resolve_path(a.outputs["output_dir"]) / "evidence.json").read_text())

    # --- FHIR exports ---------------------------------------------------------------------------
    def exports(self) -> list[Path]:
        root = self.var / "fhir"
        return sorted(root.glob("*/bundle.json"), key=lambda p: p.stat().st_mtime) if root.exists() else []

    def outputs(self) -> list[dict]:
        """AI outputs (AIAST-labelled resources) in exported bundles, newest export wins."""
        found = {}
        for path in self.exports():
            bundle = json.loads(path.read_text())
            for e in bundle["entry"]:
                r = e["resource"]
                if any(s.get("code") == "AIAST" and s.get("system") == t.CS_OBSERVATION_VALUE
                       for s in r.get("meta", {}).get("security", [])):
                    found[r["id"]] = {"id": r["id"], "resourceType": r["resourceType"],
                                      "label": _label(r), "status": r.get("status"),
                                      "profile": (r.get("meta", {}).get("profile") or [None])[0],
                                      "export": path.parent.name, "ai_asserted": True}
        return list(found.values())

    def export_containing(self, ref: str) -> Path | None:
        for path in reversed(self.exports()):
            bundle = json.loads(path.read_text())
            if any(f"{e['resource']['resourceType']}/{e['resource']['id']}" == ref for e in bundle["entry"]):
                return path
        return None


def _rid(*parts: str) -> str:
    from adapters.fhir.resources import rid

    return rid(*parts)


def _label(r: dict) -> str:
    if r["resourceType"] == "Observation":
        return r.get("code", {}).get("text", "Observation")
    if r["resourceType"] == "RiskAssessment":
        return "RiskAssessment: " + r.get("prediction", [{}])[0].get("outcome", {}).get("text", "")
    return r.get("type", {}).get("text") or r.get("description") or r["resourceType"]
