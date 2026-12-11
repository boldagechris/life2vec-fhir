"""Comparison baseline (Phase 6 follow-up): the same lineage as a Workflow Run RO-Crate.

The execution manifests behind the FHIR export are written as an RO-Crate 1.3 conforming to the
**Process Run Crate 0.6** profile (https://w3id.org/ro/wfrun/process/0.6): one ``CreateAction``
per manifest, linked through ``object`` / ``result`` (the profile's "implicit workflow"). The
richer Workflow and Provenance Run Crate profiles need a workflow definition, which this pipeline
does not have.

Mapping rule, the same as for FHIR: use every defined term that fits (RO-Crate 1.3 context,
schema.org, the profile); otherwise a ``PropertyValue`` (name/value) in ``object`` or ``result``,
which the profile allows for values that are not files; otherwise only the attached manifest file.
Terms used, all checked against the RO-Crate 1.3 context or the profile: CreateAction, startTime,
endTime, actionStatus, instrument, object, result, identifier, description, SoftwareApplication,
version, url, softwareRequirements, Profile, File (= schema:MediaObject), sha256, contentSize,
encodingFormat, Dataset, version, PropertyValue, propertyID, value, about, digitalSourceType (with the IPTC
values TrainedAlgorithmicMediaDigitalSource and CompositeWithTrainedAlgorithmicMediaDigitalSource), DefinedTerm.

Completeness is then measured with the same field list and levels as ``completeness.py``:
* ``structured``: the value is in a defined property of an entity (not ``description``, not
  inside a PropertyValue);
* ``convention``: the value is a PropertyValue whose ``name`` is the manifest key;
* ``free-text``: only inside ``description``;
* ``attachment``: only inside an attached file (the manifests);
* ``absent``.
One matcher is added for both standards: a pinned requirement ``"name==version"`` counts as
structured when a SoftwareApplication carries that ``name`` and ``version`` (FHIR has no
such element, so it never applies there).
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

from data.synthetic.generator import sha256_file
from provenance.environment import REPO_ROOT
from provenance.manifest import ExecutionManifest, ManifestStore

from .completeness import LEVELS, MIN_UNIQUE, SPEC_FIELDS, _get, _in_payload, _name, leaves

PROFILE = "https://w3id.org/ro/wfrun/process/0.6"
RO_CRATE = "https://w3id.org/ro/crate/1.3"
CONTEXT = "https://w3id.org/ro/crate/1.3/context"
KINDS = ["data-generation", "preprocessing", "training", "evaluation", "inference", "analysis"]
FREE_TEXT = {"description"}


def _abs(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else REPO_ROOT / path


FORMATS = {".csv": "text/csv", ".tsv": "text/tab-separated-values", ".json": "application/json",
           ".npz": "application/octet-stream", ".pt": "application/octet-stream"}


def _file(graph: dict, crate: Path, rel: str, src: Path, name: str | None = None, **extra) -> dict:
    target = crate / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, target)
    entity = {"@id": rel, "@type": "File", "name": name or src.name, "contentSize": str(target.stat().st_size),
              "sha256": sha256_file(target), "encodingFormat": FORMATS.get(target.suffix, "application/octet-stream"),
              **extra}
    graph[rel] = entity
    return entity


def _pv(graph: dict, run_id: str, path: str, value) -> dict:
    pid = f"#pv-{run_id[:8]}-{path}"
    graph[pid] = {"@id": pid, "@type": "PropertyValue", "name": _name(path), "propertyID": path, "value": value}
    return {"@id": pid}


def _software(graph: dict, name: str, version: str, url: str, requirements: list[dict] = ()) -> dict:
    # RO-Crate 1.3 (as checked by roc-validator): a SoftwareApplication MUST have name, url and version.
    # The profile also allows softwareVersion but says not to give both, so only version is used.
    # An absolute id where one identifies exactly this release (recommended by the profile)
    local = "#software-" + "".join(c if c.isalnum() or c in "-._" else "-" for c in f"{name}-{version}")
    sid = url if url.startswith("https://pypi.org/project/") or "/tree/" in url else local
    entity = {"@id": sid, "@type": "SoftwareApplication", "name": name, "version": version, "url": url}
    if requirements:
        entity["softwareRequirements"] = list(requirements)
    graph[sid] = entity
    return {"@id": sid}


def export(store: ManifestStore, inference_run_id: str, out: Path) -> Path:
    """Write the crate for the lineage of one inference run (and its analysis) to ``out``."""
    from provenance.lineage import resolve

    L = resolve(store, inference_run_id)
    runs = {"data-generation": L.data_generation, "preprocessing": L.preprocessing, "training": L.training,
            "evaluation": L.evaluation, "inference": L.inference, "analysis": L.analyses[-1] if L.analyses else None}
    runs = {k: m for k, m in runs.items() if m is not None}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    graph: dict[str, dict] = {}

    # Dataset: a directory data entity with its tables (sha256 per file) and its manifest
    ds_dir = _abs(L.data_generation.outputs["dataset_dir"])
    ds = L.dataset_manifest
    parts = [_file(graph, out, f"dataset/{t['file']}", ds_dir / t["file"]) for t in ds["tables"].values()]
    parts.append(_file(graph, out, "dataset/manifest.json", ds_dir / "manifest.json", encodingFormat="application/json"))
    graph["dataset/"] = {"@id": "dataset/", "@type": "Dataset", "name": ds["dataset_id"], "version": ds["version"],
                         "description": ds["synthetic_notice"], "hasPart": [{"@id": p["@id"]} for p in parts]}
    graph["#dataset-checksum"] = {"@id": "#dataset-checksum", "@type": "PropertyValue", "name": "checksum_sha256",
                                  "propertyID": "dataset.checksum_sha256", "value": ds["checksum"]["value"]}
    graph["dataset/"]["identifier"] = [{"@id": "#dataset-checksum"}]

    model_dir = _abs(L.training.outputs["model_dir"])
    model_info = L.training.outputs["model_info"]
    model = _file(graph, out, "model/model.pt", model_dir / "model.pt", name=model_info["name"],
                  version=model_info["version"], identifier=model_info["checkpoint_sha256"])
    vocab = _file(graph, out, "model/vocab.tsv", model_dir / "vocab.tsv", encodingFormat="text/tab-separated-values")
    results = {"data-generation": [{"@id": "dataset/"}], "preprocessing": [{"@id": vocab["@id"]}],
               "training": [{"@id": model["@id"]}]}  # the vocabulary is preprocessing's output; training uses it
    emb_dir = _abs(L.inference.outputs["output_dir"])
    # AI marking, the counterpart of AIAST: schema:digitalSourceType with IPTC digital source types
    # (both in the RO-Crate 1.3 context). Embeddings are produced by the model; analysis outputs combine
    # model-derived and source-data results.
    emb = _file(graph, out, "outputs/embeddings.npz", emb_dir / L.inference.outputs["embeddings"]["file"],
                digitalSourceType={"@id": "http://schema.org/TrainedAlgorithmicMediaDigitalSource"})
    results["inference"] = [{"@id": emb["@id"]}]
    if "analysis" in runs:
        a_dir = _abs(runs["analysis"].outputs["output_dir"])
        results["analysis"] = [{"@id": _file(graph, out, f"outputs/{f.name}", f, digitalSourceType={
            "@id": "http://schema.org/CompositeWithTrainedAlgorithmicMediaDigitalSource"})["@id"]}
            for f in sorted(a_dir.glob("*.json")) if f.name != "analysis_manifest.json"]  # copy of manifests/
    objects = {"data-generation": [], "preprocessing": [{"@id": "dataset/"}],
               "training": [{"@id": "dataset/"}, {"@id": vocab["@id"]}],
               "evaluation": [{"@id": "dataset/"}, {"@id": model["@id"]}],
               "inference": [{"@id": "dataset/"}, {"@id": model["@id"]}],
               "analysis": [{"@id": "dataset/"}, {"@id": emb["@id"]}]}

    actions = []
    for kind, m in runs.items():
        aid = f"#run-{m.run_id}"
        deps = [_software(graph, name, version, f"https://pypi.org/project/{name}/{version}/")
                for name, version in (pin.split("==", 1) for pin in m.dependencies.get("all_packages", []))]
        deps.append(_software(graph, "Python", m.environment["python"], "https://www.python.org/"))
        deps.append(_software(graph, m.code["upstream"]["name"], m.code["upstream"]["commit"], m.code["upstream"]["url"]))
        commit = m.code.get("git_commit") or "uncommitted"
        tool_url = (f"https://github.com/boldagechris/life2vec-fhir/tree/{commit}" if not m.code.get("git_dirty")
                    else "https://github.com/boldagechris/life2vec-fhir")  # a dirty worktree has no tree URL
        # One tool per commit: every kind of run executes the same life2vec-fhir code (the action names the kind)
        tool = _software(graph, "life2vec-fhir", commit, tool_url, deps)
        params = [_pv(graph, m.run_id, p, v) for p, v in leaves(m.parameters, "parameters")]
        if m.random_seed is not None:
            params.append(_pv(graph, m.run_id, "random_seed", m.random_seed))
        metrics = [_pv(graph, m.run_id, p, v) for p, v in leaves(m.metrics, "metrics")]
        action = {"@id": aid, "@type": "CreateAction", "name": f"{kind} run {m.run_id}", "identifier": m.run_id,
                  "description": m.task_definition, "startTime": m.started_at, "endTime": m.ended_at,
                  "actionStatus": {"@id": "http://schema.org/CompletedActionStatus"}, "instrument": tool,
                  "object": objects[kind] + params, "result": results.get(kind, []) + metrics}
        graph[aid] = action
        actions.append({"@id": aid})
        # The manifest itself, attached and declared to be about this action (FHIR export attaches it too)
        _file(graph, out, f"manifests/{m.run_id}.json", store.path(m.run_id), encodingFormat="application/json",
              about={"@id": aid})

    files = [{"@id": k} for k, v in graph.items() if v.get("@type") == "File" and not k.startswith("dataset/")]
    root = {"@id": "./", "@type": "Dataset", "name": f"life2vec-fhir lineage of inference run {inference_run_id}",
            "description": "SYNTHETIC research prototype data. Execution records of one life2vec-fhir lineage as a "
                           "Process Run Crate (comparison baseline for the FHIR export).",
            "datePublished": L.inference.ended_at[:10], "license": {"@id": "https://spdx.org/licenses/MIT"},
            "conformsTo": {"@id": PROFILE}, "hasPart": [{"@id": "dataset/"}, *files], "mentions": actions}
    descriptor = {"@id": "ro-crate-metadata.json", "@type": "CreativeWork", "conformsTo": {"@id": RO_CRATE},
                  "about": {"@id": "./"}}
    contextual = [{"@id": "http://schema.org/TrainedAlgorithmicMediaDigitalSource", "@type": "DefinedTerm",
                   "name": "Trained algorithmic media (IPTC digital source type)"},
                  {"@id": "http://schema.org/CompositeWithTrainedAlgorithmicMediaDigitalSource", "@type": "DefinedTerm",
                   "name": "Composite with trained algorithmic media (IPTC digital source type)"},
                  {"@id": "http://schema.org/CompletedActionStatus", "@type": "ActionStatusType",
                   "name": "CompletedActionStatus"},
                  {"@id": PROFILE, "@type": ["CreativeWork", "Profile"], "name": "Process Run Crate", "version": "0.6"},
                  {"@id": "https://spdx.org/licenses/MIT", "@type": "CreativeWork", "name": "MIT License"}]
    # Compacted JSON-LD: single values, not one-element lists (RO-Crate 1.3 recommendation)
    entities = [{k: (v[0] if isinstance(v, list) and len(v) == 1 else v) for k, v in e.items()}
                for e in [descriptor, root, *graph.values(), *contextual]]
    doc = {"@context": CONTEXT, "@graph": entities}
    (out / "ro-crate-metadata.json").write_text(json.dumps(doc, indent=2) + "\n")
    return out


class CrateIndex:
    """Where manifest values are reachable in a crate, by the levels of ``completeness.py``."""

    def __init__(self, crate: Path, entities: list[dict]):
        self.sites, self.labelled, self.software, self.attachments = [], [], set(), []
        self.types = {e["@id"]: e.get("@type") for e in entities}
        for e in entities:
            if e.get("@type") == "PropertyValue":
                self.labelled.append((e["@id"], e.get("name"), e.get("value")))
                continue
            if e.get("@type") == "SoftwareApplication":
                self.software.add((e.get("name"), e.get("version")))
            for prop, v in e.items():
                for x in v if isinstance(v, list) else [v]:
                    if not isinstance(x, dict) and prop not in ("@id", "@type"):
                        self.sites.append((e["@id"], prop, x))
            if e.get("@type") == "File" and e.get("encodingFormat") == "application/json":
                self.attachments.append((e["@id"], json.loads((crate / e["@id"]).read_text())))

    def locate(self, path: str, value) -> tuple[str, list[str]]:
        if isinstance(value, str) and "==" in value and value.split("==", 1)[1] and len(value) >= MIN_UNIQUE:
            if tuple(value.split("==", 1)) in self.software:  # a pinned requirement
                return "structured", [f"SoftwareApplication {value}"]
        if isinstance(value, str) and len(value) >= MIN_UNIQUE:
            hits = [f"{eid}.{prop}" for eid, prop, x in self.sites if x == value and prop not in FREE_TEXT]
            if hits:
                return "structured", hits[:3]
            if any(x == value for _, _, x in self.labelled):
                return "convention", [eid for eid, _, x in self.labelled if x == value][:3]
            hits = [f"{eid}.{prop}" for eid, prop, x in self.sites
                    if prop in FREE_TEXT and isinstance(x, str) and value in x]
            if hits:
                return "free-text", hits[:3]
        else:
            if (_name(path), value) in self.software and isinstance(value, str):
                return "structured", [f"SoftwareApplication {_name(path)} {value}"]
            # A defined property named like the manifest key (e.g. Dataset.version for dataset.version)
            hits = [f"{eid}.{prop}" for eid, prop, x in self.sites  # not a coincidental package version
                    if prop == _name(path) and type(x) is type(value) and x == value
                    and self.types.get(eid) != "SoftwareApplication"]
            if hits:
                return "structured", hits[:3]
            hits = [eid for eid, name, x in self.labelled
                    if name == _name(path) and type(x) is type(value) and x == value]
            if hits:
                return "convention", hits[:3]
        found = [eid for eid, payload in self.attachments if _in_payload(payload, path, value)]
        return ("attachment", found[:3]) if found else ("absent", [])


def _trace(graph: dict[str, dict], start: str) -> set[str]:
    """Everything reachable from an output: the action that produced it (``result``), that action's
    other results, its object / instrument (and its requirements), recursively, plus files ``about``
    an action."""
    def refs(value):
        return value if isinstance(value, list) else [value] if value else []

    produced_by = {r["@id"]: aid for aid, a in graph.items() if a.get("@type") == "CreateAction"
                   for r in refs(a.get("result"))}
    about = {}
    for fid, f in graph.items():
        if isinstance(f.get("about"), dict):
            about.setdefault(f["about"]["@id"], []).append(fid)
    seen, todo = set(), [start]
    while todo:
        node = todo.pop()
        if node in seen or node not in graph:
            continue
        seen.add(node)
        e = graph[node]
        if node in produced_by:
            todo.append(produced_by[node])
        todo += about.get(node, [])
        for prop in ("object", "instrument", "softwareRequirements", "identifier", "hasPart"):
            for ref in e.get(prop, []) if isinstance(e.get(prop), list) else [e.get(prop)]:
                if isinstance(ref, dict) and "@id" in ref:
                    todo.append(ref["@id"])
        for ref in refs(e.get("result")):  # everything the action lists as its result (files, metric values)
            todo.append(ref["@id"])
    return seen


def field_levels(index: CrateIndex, manifest: ExecutionManifest) -> list[dict]:
    rows = []
    for name, attrs in SPEC_FIELDS:
        items = [x for a in attrs for x in leaves(_get(manifest, a), a)]
        located = [(p, v, *index.locate(p, v)) for p, v in items]
        counts = Counter(level for *_, level, _ in located)
        rows.append({"field": name, "n_values": len(items),
                     "level": max((lv for *_, lv, _ in located), key=LEVELS.index) if located else "not recorded",
                     "counts": {lv: counts[lv] for lv in LEVELS if counts[lv]}})
    return rows


def evaluate(store: ManifestStore, inference_run_id: str, crate: Path) -> dict:
    from provenance.lineage import resolve

    doc = json.loads((crate / "ro-crate-metadata.json").read_text())
    graph = {e["@id"]: e for e in doc["@graph"]}
    L = resolve(store, inference_run_id)
    runs = {"data-generation": L.data_generation, "preprocessing": L.preprocessing, "training": L.training,
            "evaluation": L.evaluation, "inference": L.inference, "analysis": L.analyses[-1] if L.analyses else None}
    outputs = {"inference": "outputs/embeddings.npz"}
    if runs["analysis"]:
        names = ("outputs/hypotheses.json", "outputs/patient_risk.json")  # the analysis' primary output
        outputs["analysis"] = next(k for k in names if k in graph)
    report = {}
    for producing, start in outputs.items():
        trace = _trace(graph, start)
        index = CrateIndex(crate, [graph[k] for k in trace])
        per_run = {kind: field_levels(index, m) for kind, m in runs.items()
                   if m is not None and f"#run-{m.run_id}" in trace}
        report[producing] = {"output": start, "trace_size": len(trace), "runs": per_run}
    return report


# Why a field differs between the two exports: a property of the standard, or of this project's mapping
DIFFERENCES = {
    "Run identifier": ("standard", "R4 Provenance has no identifier, so the run id sits on the manifest "
                                   "DocumentReference under a project system; an RO-Crate action has schema:identifier"),
    "Model checkpoint checksum": ("standard", "R4 Attachment.hash is SHA-1 only (G-04); RO-Crate File maps to "
                                              "schema:MediaObject, which has sha256"),
    "Output checksum": ("standard", "as for the checkpoint: schema:sha256 on File vs a project identifier system"),
    "Dataset version": ("standard", "no R4 element for a dataset version (G-06); schema:Dataset has version"),
    "Model parameters": ("standard", "R4 has no base element for activity parameters (G-05); the profile allows "
                                     "PropertyValue. FHIR custom extensions (avoided in this project) would reach "
                                     "the same convention level"),
    "Random seed": ("standard", "as for parameters"),
    "Evaluation metrics": ("standard", "as for parameters: PropertyValue in an action's result"),
    "Preprocessing version": ("standard", "as for parameters (a PropertyValue of the preprocessing action)"),
    "Token vocabulary version": ("standard", "as for parameters; the vocabulary file's sha256 is structured in both"),
    "Input references": ("mixed", "inputs are linked in both (Provenance.entity, CreateAction.object); the split sizes "
                                  "reach RO-Crate as preprocessing PropertyValues"),
    "Git commit": ("mapping", "the FHIR export records the code version once, on the training run's pipeline Device; "
                              "per-run software Devices as Provenance agents would carry each run's commit (convention)"),
    "Dataset identifier": ("mapping", "the FHIR export puts the dataset id on the Group (context, not on the derivation "
                                      "trace) and in descriptions; an identifier on the dataset DocumentReference would "
                                      "reach convention level"),
    "Task definition": ("mapping", "the FHIR export writes its own short Provenance.activity.text; the manifest's task "
                                   "definition could go there as free text too"),
}


def compare(store: ManifestStore, inference_run_id: str, crate: Path) -> dict:
    """Field levels of the producing runs in the FHIR export and in the crate, side by side."""
    from adapters.fhir.bundle import collection
    from provenance.lineage import build, resolve

    from . import completeness

    L = resolve(store, inference_run_id)
    built = build(L, store)
    manifests = {"inference": L.inference, "training": L.training, "preprocessing": L.preprocessing,
                 "data-generation": L.data_generation}
    if L.evaluation:
        manifests["evaluation"] = L.evaluation
    if L.analyses:
        manifests["analysis"] = L.analyses[-1]
    fhir = completeness.evaluate(collection(built.resources, inference_run_id), built.roles, manifests)
    crate_report = evaluate(store, inference_run_id, crate)

    fhir_by_run = {}
    for o in fhir["outputs"]:
        producing = "inference" if o["output"] == f"DocumentReference/{built.roles['embeddings_doc']['id']}" else "analysis"
        fhir_by_run.setdefault(producing, ({f["field"]: f["level"] for f in o["fields"]}, o["lineage"]))
    out = {}
    for producing, (levels, lineage) in fhir_by_run.items():
        crate_levels = {f["field"]: f["level"] for f in crate_report[producing]["runs"][producing]}
        fields = [{"field": f, "fhir": levels[f], "rocrate": crate_levels[f],
                   **({"cause": DIFFERENCES.get(f, ("unexplained", ""))[0],
                       "why": DIFFERENCES.get(f, ("", "not yet analysed"))[1]} if levels[f] != crate_levels[f] else {})}
                  for f in levels]
        upstream = {kind: {"fhir": dict(Counter(lv.values())),
                           "rocrate": dict(Counter(f["level"] for f in crate_report[producing]["runs"].get(kind, [])))
                           or "not on the trace"}
                    for kind, lv in lineage.items()}
        out[producing] = {"fhir_levels": dict(Counter(levels.values())),
                          "rocrate_levels": dict(Counter(crate_levels.values())),
                          "fields": fields, "upstream_runs": upstream}
    return out


def validate(crate: Path) -> dict:
    """roc-validator (pinned) against Process Run Crate 0.6, at REQUIRED and RECOMMENDED severity."""
    import re
    import subprocess

    result = {"validator": "roc-validator 0.14.0", "profile": "process-run-crate-0.6"}
    for level in ("required", "recommended"):
        proc = subprocess.run(["rocrate-validator", "-y", "--disable-color", "validate", "-p", "process-run-crate-0.6",
                               "-l", level, "--verbose", "--no-paging", str(crate)],
                              capture_output=True, text=True, env={**__import__("os").environ, "COLUMNS": "200"})
        text = proc.stdout + proc.stderr
        unmet = sorted({re.sub(r"\s+", " ", m).strip() for m in re.findall(r"\[ ([a-z0-9._-]+ \]: [^\n]+)", text)})
        result[level] = {"valid": "[OK] RO-Crate is a valid" in text, "exit_code": proc.returncode,
                         "unmet_requirements": unmet}
    return result

