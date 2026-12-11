"""Reproducibility (Phase 6): run the whole workflow twice from scratch with the same seeds, in
separate workspaces, and compare what came out.

Each replicate runs the same CLIs as ``make demo`` (data -> train -> evaluate -> embed ->
hypotheses -> export) as subprocesses, because the upstream code changes the working directory.
The comparison is by SHA-256 for files, field by field for manifests, and resource by resource
for the FHIR export, so every difference is listed rather than summarised away.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from provenance.environment import REPO_ROOT, portable_path
from provenance.manifest import ManifestStore

from .completeness import leaves

KINDS = ["data-generation", "preprocessing", "training", "evaluation", "inference", "analysis"]


def _cli(var: Path, *args: str) -> str:
    cmd = [sys.executable, "-m", *args, "--var", str(var)]
    done = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(args[:2])} failed ({done.returncode}):\n{done.stderr[-3000:]}")
    return done.stdout


def run_replicate(var: Path, n_persons: int, seed: int, config: Path) -> dict:
    """The full workflow into a fresh workspace; returns its run ids and wall time."""
    if var.exists():
        shutil.rmtree(var)
    t0 = time.monotonic()
    _cli(var, "data.synthetic", "--n-persons", str(n_persons), "--seed", str(seed))
    dataset = next((var / "datasets").iterdir())
    out = _cli(var, "adapters.life2vec", "train", "--dataset", str(dataset), "--config", str(config))
    model = Path(next(line.split("=", 1)[1] for line in out.splitlines() if line.startswith("model_dir=")))
    _cli(var, "adapters.life2vec", "evaluate", "--dataset", str(dataset), "--model", str(model))
    _cli(var, "adapters.life2vec", "embed", "--dataset", str(dataset), "--model", str(model))
    _cli(var, "hypotheses")
    _cli(var, "provenance", "export")
    store = ManifestStore(var / "manifests")
    return {"var": portable_path(var), "seconds": round(time.monotonic() - t0, 1),
            "runs": {k: [m.run_id for m in store.find(kind=k)] for k in KINDS}}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest_diff(a: dict, b: dict) -> list[str]:
    la, lb = dict(leaves(a)), dict(leaves(b))
    return sorted(k for k in la.keys() | lb.keys() if la.get(k) != lb.get(k))


def _strip_ids(paths: list[str]) -> list[str]:
    """Collapse list indices so the same difference in many entries is reported once."""
    import re

    return sorted({re.sub(r"\[\d+\]", "[]", p) for p in paths})


def compare(var_a: Path, var_b: Path) -> dict:
    sa, sb = ManifestStore(var_a / "manifests"), ManifestStore(var_b / "manifests")
    ma = {k: sa.find(kind=k)[-1] for k in KINDS}
    mb = {k: sb.find(kind=k)[-1] for k in KINDS}

    artefacts = {}
    for kind in KINDS:
        ca, cb = ma[kind].output_checksums, mb[kind].output_checksums
        for name in sorted(ca.keys() | cb.keys()):
            artefacts[f"{kind}:{name}"] = {"a": ca.get(name), "b": cb.get(name), "identical": ca.get(name) == cb.get(name)}
    # Files the manifests record as outputs, re-hashed from disk (the manifest could be wrong)
    for kind, rel in [("training", "model.pt"), ("inference", "embeddings.npz"),
                      ("analysis", "hypotheses.json"), ("analysis", "evidence.json")]:
        def file_of(var, m):
            d = Path(m.outputs.get("output_dir") or m.outputs.get("model_dir") or "")
            d = d if d.is_absolute() else REPO_ROOT / d
            return d / rel
        fa, fb = file_of(var_a, ma[kind]), file_of(var_b, mb[kind])
        if fa.exists() and fb.exists():
            ha, hb = _sha(fa), _sha(fb)
            artefacts[f"{kind}:{rel} (re-hashed on disk)"] = {"a": ha, "b": hb, "identical": ha == hb,
                                                              "matches_manifest": ha == ma[kind].output_checksums.get(rel)}

    metrics = {k: {"identical": ma[k].metrics == mb[k].metrics} for k in ("evaluation", "analysis")}
    manifests = {k: {"run_id_identical": ma[k].run_id == mb[k].run_id,
                     "differing_fields": _strip_ids(_manifest_diff(ma[k].model_dump(mode="json"),
                                                                   mb[k].model_dump(mode="json")))}
                 for k in KINDS}

    def bundle(var, m):
        return {f"{e['resource']['resourceType']}/{e['resource']['id']}": e["resource"]
                for e in json.loads((var / "fhir" / m.run_id / "bundle.json").read_text())["entry"]}
    ba, bb = bundle(var_a, ma["inference"]), bundle(var_b, mb["inference"])
    shared = ba.keys() & bb.keys()
    differing = {}
    for k in sorted(shared):
        if ba[k] != bb[k]:
            differing[k] = _strip_ids(_manifest_diff(ba[k], bb[k]))
    by_type: dict[str, int] = {}
    for k in differing:
        by_type[k.split("/")[0]] = by_type.get(k.split("/")[0], 0) + 1
    fhir = {"resources_a": len(ba), "resources_b": len(bb), "same_ids": len(shared),
            "only_in_a": sorted(ba.keys() - bb.keys()), "only_in_b": sorted(bb.keys() - ba.keys()),
            "identical_resources": len(shared) - len(differing), "differing_resources": len(differing),
            "differing_by_type": by_type,
            "differing_paths": sorted({p for ps in differing.values() for p in ps})}
    return {"artefacts": artefacts, "metrics": metrics, "manifests": manifests, "fhir_export": fhir,
            "all_artefacts_identical": all(a["identical"] for a in artefacts.values())}


def evaluate(root: Path, n_persons: int = 1000, seed: int = 42, config: Path = Path("configs/demo.json")) -> dict:
    reps = [run_replicate(root / name, n_persons, seed, config) for name in ("replicate-a", "replicate-b")]
    result = compare(root / "replicate-a", root / "replicate-b")
    return {"method": __doc__.split("\n\n")[1].replace("\n", " "),
            "settings": {"n_persons": n_persons, "seed": seed, "config": str(config)},
            "replicates": reps, **result}
