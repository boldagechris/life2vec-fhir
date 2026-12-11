"""Provenance completeness (Phase 6): how much of an execution manifest (spec §7) a FHIR
consumer can reach by following references back from an AI output.

Method. The ground truth is the manifest of the run that produced the output. Each §7 field is
flattened to leaf values. The resources reachable from the output through FHIR references
(``graph.trace_back``, origin ``fhir`` only) are then searched for each value, and the leaf is
classified by the best place it was found:

* ``structured``: the exact value sits in a non-narrative FHIR element under an HL7-defined
  system or element (e.g. ``Provenance.occurredPeriod.start``, ``Provenance.target``).
* ``convention``: the exact value sits in a structured element, but its meaning comes only from a
  project-local identifier system (``http://example.org/...``) or a free-text ``type.text`` /
  ``code.text`` label. Machine-readable, but not interoperable without this project's documentation.
* ``free-text``: only inside narrative, ``description``, ``note``, ``valueString`` etc.
* ``attachment``: only inside a base64 attachment (manifest JSON, model card Markdown) of a
  resource on the trace. FHIR carries the bytes, not the semantics.
* ``absent``: not reachable through FHIR at all; only the manifest store has it.

Values are matched by equality, never guessed. Strings of at least 8 characters (ids, hashes,
timestamps, descriptions) match exactly, or as a substring of free text and Markdown. Shorter
strings, numbers and booleans ("1.0.0", 0, false) would match by coincidence, so they count only
where they carry the same key: a FHIR element labelled with it (``Device.property.type.text``,
``Device.version.type.text``, ``component.code.text``) or the same JSON key inside an attachment.
Coded elements (``code``, ``system``) are never matched: a manifest value equal to a terminology
code is a coincidence. Matching shows that a value is *reachable*, not which run an element
describes (a commit shared by two runs matches either).
"""

from __future__ import annotations

import base64
import json
from collections import Counter
from dataclasses import dataclass

from adapters.fhir import terminology as t
from provenance.graph import build_graph, key, trace_back
from provenance.manifest import ExecutionManifest

LEVELS = ["structured", "convention", "free-text", "attachment", "absent"]
FREE_TEXT_KEYS = {"div", "text", "description", "note", "valueString", "rationale", "title"}
SKIP_KEYS = {"data"}  # attachment payloads are searched separately, decoded

# Spec §7 fields -> manifest attribute(s) holding them
SPEC_FIELDS: list[tuple[str, tuple[str, ...]]] = [
    ("Run identifier", ("run_id",)),
    ("Execution start time", ("started_at",)),
    ("Execution end time", ("ended_at",)),
    ("Model identifier", ("model.model_id",)),
    ("Model version", ("model.version",)),
    ("Model checkpoint checksum", ("model.checkpoint_sha256",)),
    ("Git commit", ("code.git_commit", "code.upstream.commit")),
    ("Dataset identifier", ("dataset.dataset_id",)),
    ("Dataset version", ("dataset.version",)),
    ("Dataset checksum", ("dataset.checksum_sha256",)),
    ("Preprocessing version", ("preprocessing_version",)),
    ("Token vocabulary version", ("token_vocabulary",)),
    ("Input references", ("inputs",)),
    ("Task definition", ("task_definition",)),
    ("Model parameters", ("parameters",)),
    ("Random seed", ("random_seed",)),
    ("Software dependencies", ("dependencies",)),
    ("Execution environment", ("environment",)),
    ("Output references", ("outputs",)),
    ("Output checksum", ("output_checksums",)),
    ("Evaluation metrics", ("metrics",)),
    ("Human involvement", ("human_involvement",)),
    ("Known limitations", ("limitations",)),
]
# Shorter strings ("1.0.0", "cpu") match coincidentally, so like numbers they need a matching key
MIN_UNIQUE = 8


def leaves(value, path: str = "") -> list[tuple[str, object]]:
    """Flatten to (key path, scalar) pairs; None and empty containers have no leaves."""
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in leaves(v, f"{path}.{k}" if path else k)]
    if isinstance(value, list):
        return [x for i, v in enumerate(value) for x in leaves(v, f"{path}[{i}]")]
    return [] if value is None else [(path, value)]


@dataclass
class Site:
    resource: str
    path: str
    value: object
    convention: bool  # meaning carried by a project-local system or a text label


def _walk(node, path: str, resource: str, convention: bool, out: list[Site]) -> None:
    if isinstance(node, dict):
        system = node.get("system", "")
        here = convention or (isinstance(system, str) and system.startswith(t.ID_BASE))
        for k, v in node.items():
            if k in SKIP_KEYS:
                continue
            _walk(v, f"{path}.{k}", resource, here or (k == "value" and _labelled(node)), out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk(v, f"{path}[{i}]", resource, convention, out)
    else:
        out.append(Site(resource, path, node, convention))


def _labelled(node: dict) -> bool:
    """``{"type": {"text": ...}, "value": ...}`` (e.g. Device.version): the label is free text."""
    label = node.get("type")
    return isinstance(label, dict) and "text" in label and "coding" not in label


def _is_free_text(path: str) -> bool:
    last = path.rsplit(".", 1)[-1].split("[")[0]
    return last in FREE_TEXT_KEYS


def _attachments(res: dict) -> list[tuple[str, object]]:
    """Decoded attachment payloads: parsed JSON when possible, else text."""
    out = []
    for i, c in enumerate(res.get("content", [])):
        data = c.get("attachment", {}).get("data")
        if not data:
            continue
        raw = base64.b64decode(data).decode("utf-8", errors="replace")
        try:
            out.append((f"content[{i}].attachment.data", json.loads(raw)))
        except json.JSONDecodeError:
            out.append((f"content[{i}].attachment.data", raw))
    return out


def _labelled_values(res: dict) -> list[tuple[str, str, object]]:
    """(label, path, value) for elements that carry their own text label: Device.property,
    Device.version and Observation.component."""
    out = []
    for i, p in enumerate(res.get("property", [])):
        for q in p.get("valueQuantity", []):
            out.append((p.get("type", {}).get("text", ""), f"property[{i}]", q.get("value")))
    for i, v in enumerate(res.get("version", [])):
        out.append((v.get("type", {}).get("text", ""), f"version[{i}]", v.get("value")))
    for i, c in enumerate(res.get("component", [])):
        value = c.get("valueQuantity", {}).get("value", c.get("valueString"))
        out.append((c.get("code", {}).get("text", ""), f"component[{i}]", value))
    return out


def _name(path: str) -> str:
    return path.rsplit(".", 1)[-1].split("[")[0]


def _unique(value) -> bool:
    return isinstance(value, str) and len(value) >= MIN_UNIQUE


class Index:
    """Searchable view of the resources on one output's FHIR trace."""

    def __init__(self, resources: list[dict]):
        self.sites: list[Site] = []
        self.attachments: list[tuple[str, object]] = []
        self.labelled: list[tuple[str, str, str, object]] = []
        for res in resources:
            k = key(res)
            _walk(res, "", k, False, self.sites)
            self.attachments += [(f"{k}.{p}", payload) for p, payload in _attachments(res)]
            self.labelled += [(k, label, p, v) for label, p, v in _labelled_values(res)]

    def locate(self, path: str, value) -> tuple[str, list[str]]:
        """Best level at which the manifest value at ``path`` is reachable, and where."""
        if _unique(value):
            # Terminology codes (Coding.code/system) equal a manifest value only by coincidence ("performer")
            exact = [s for s in self.sites if s.value == value and _name(s.path) not in ("code", "system")]
            hits = {
                "structured": [s for s in exact if not s.convention and not _is_free_text(s.path)],
                "convention": [s for s in exact if s.convention and not _is_free_text(s.path)],
                "free-text": [s for s in self.sites if isinstance(s.value, str) and _is_free_text(s.path)
                              and value in s.value],
            }
            for level in ("structured", "convention", "free-text"):
                if hits[level]:
                    return level, sorted({f"{s.resource}{s.path}" for s in hits[level]})[:3]
        else:
            # Short strings, numbers, booleans: only in an element named like the manifest key (same rule
            # as for RO-Crate), or where FHIR labels the value with the manifest key
            named = [f"{s.resource}{s.path}" for s in self.sites
                     if _name(s.path) == _name(path) and type(s.value) is type(value) and s.value == value
                     and not s.convention and not _is_free_text(s.path)]
            if named:
                return "structured", named[:3]
            found = [f"{r}.{p}" for r, label, p, v in self.labelled
                     if label == _name(path) and type(v) is type(value) and v == value]
            if found:
                return "convention", found[:3]
        found = [where for where, payload in self.attachments if _in_payload(payload, path, value)]
        if found:
            return "attachment", found[:3]
        return "absent", []


def _in_payload(payload, path: str, value) -> bool:
    if isinstance(payload, str):  # Markdown (model card)
        return _unique(value) and value in payload
    return any(type(v) is type(value) and v == value and (_unique(value) or _name(p) == _name(path))
               for p, v in leaves(payload))


def _get(manifest: ExecutionManifest, attr: str):
    obj = manifest.model_dump(mode="json")
    for part in attr.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return obj


def field_report(index: Index, manifest: ExecutionManifest) -> list[dict]:
    rows = []
    for name, attrs in SPEC_FIELDS:
        items = [x for a in attrs for x in leaves(_get(manifest, a), a)]
        located = [(p, v, *index.locate(p, v)) for p, v in items]
        counts = Counter(level for *_, level, _ in located)
        rows.append({
            "field": name,
            "manifest_keys": list(attrs),
            "n_values": len(items),
            # A field is only as reachable as its least reachable value
            "level": max((level for *_, level, _ in located), key=LEVELS.index) if located else "not recorded",
            "counts": {lv: counts[lv] for lv in LEVELS if counts[lv]},
            "values": {p: {"level": level, "where": where} for p, v, level, where in located},
        })
    return rows


def chain_report(trace: set[str], roles: dict[str, dict], analysis: bool, informed_only: bool = False) -> list[dict]:
    """Spec §9: output -> inference execution -> checkpoint -> training execution -> training
    dataset -> source data documentation -> preprocessing and tokenisation.

    ``informed_only``: the AI only chose what to compute (AI agents are informants), so the output
    was not derived from inference and the inference steps do not apply."""
    steps = [("Analysis execution (manifest)", "analysis_manifest")] if analysis else []
    steps += [
        ("Inference execution (manifest)", "inference_manifest"),
        ("Inference Provenance", "prov_inference"),
        ("Model (AI-Device, identifies the checkpoint by SHA-256)", "model"),
        ("Model card", "model_card"),
        ("Training execution (manifest)", "training_manifest"),
        ("Training Provenance", "prov_training"),
        ("Training dataset (dataset manifest)", "dataset_doc"),
        ("Source data documentation (data-generation manifest)", "data_generation_manifest"),
        ("Preprocessing and tokenisation specification", "preprocessing_doc"),
        ("Preprocessing execution (manifest)", "preprocessing_manifest"),
    ]
    not_applicable = {"inference_manifest", "prov_inference"} if informed_only else set()
    return [{"step": label, "resource": key(roles[role]) if role in roles else None,
             "applicable": role not in not_applicable,
             "reachable_via_fhir": role in roles and key(roles[role]) in trace} for label, role in steps]


def _informed_only(out_key: str, resources: dict[str, dict]) -> bool:
    """True when every AI agent of every AI-Provenance targeting the output is an informant."""
    types = [a.get("type", {}).get("coding", [{}])[0].get("code")
             for p in resources.values()
             if p["resourceType"] == "Provenance" and t.PROFILE_AI_PROVENANCE in p.get("meta", {}).get("profile", [])
             and any(tg["reference"] == out_key for tg in p.get("target", []))
             for a in p.get("agent", [])
             if any(c.get("code") == "Artificial-Intelligence" for r in a.get("role", []) for c in r.get("coding", []))]
    return bool(types) and all(x == "informant" for x in types)


def evaluate(bundle: dict, roles: dict[str, dict], manifests: dict[str, ExecutionManifest]) -> dict:
    """Completeness for every AI-asserted output in ``bundle``.

    ``roles`` comes from ``lineage.build``; ``manifests`` maps run kinds to the lineage's runs:
    ``"inference"``/``"analysis"`` produce outputs, the others are evaluated as upstream lineage. Only keys are taken from ``roles``: the content searched is ``bundle``'s,
    so passing a server copy evaluates what the server returns.
    """
    resources = {key(e["resource"]): e["resource"] for e in bundle["entry"]}
    graph = build_graph(bundle)
    ai_keys = [n["id"] for n in graph["nodes"] if n["ai_asserted"]]
    outputs = []
    for out_key in ai_keys:
        trace = set(trace_back(graph, out_key, origins=("fhir",)))
        missing = sorted(k for k in trace if k not in resources)
        index = Index([resources[k] for k in trace if k in resources])
        res = resources[out_key]
        is_embeddings = out_key == key(roles["embeddings_doc"])
        run = manifests["inference" if is_embeddings else "analysis"]
        category = "embeddings" if is_embeddings else (
            res.get("category", [{}])[0].get("text") or res["resourceType"])
        outputs.append({"output": out_key, "category": category, "producing_run": run.run_id,
                        "trace_size": len(trace), "unresolved_on_trace": missing,
                        "chain": chain_report(trace, roles, analysis=not is_embeddings,
                                              informed_only=_informed_only(out_key, resources)),
                        "fields": field_report(index, run),
                        "lineage": {kind: {f["field"]: f["level"] for f in field_report(index, m)}
                                    for kind, m in manifests.items()
                                    if kind in UPSTREAM_KINDS and key(roles[UPSTREAM_KINDS[kind]]) in trace}})
    return {"method": __doc__.split("\n\n")[1].replace("\n", " "), "outputs": outputs,
            "summary": summarise(outputs)}


# Upstream runs, evaluated when their manifest DocumentReference is on the output's trace
UPSTREAM_KINDS = {"training": "training_manifest", "evaluation": "evaluation_manifest",
                  "preprocessing": "preprocessing_manifest", "data-generation": "data_generation_manifest"}


def summarise(outputs: list[dict]) -> dict:
    by_cat: dict[str, dict] = {}
    for o in outputs:
        sig = json.dumps([(f["field"], f["level"]) for f in o["fields"]])
        c = by_cat.setdefault(o["category"], {"n_outputs": 0, "field_levels": None, "consistent": True,
                                              "chain_complete": True, "n_values": Counter()})
        c["n_outputs"] += 1
        c["chain_complete"] &= all(s["reachable_via_fhir"] for s in o["chain"] if s["applicable"])
        if c["field_levels"] is None:
            c["field_levels"] = sig
        c["consistent"] &= c["field_levels"] == sig
        for f in o["fields"]:
            c["n_values"].update(f["counts"])
    out = {}
    for cat, c in by_cat.items():
        levels = dict(json.loads(c["field_levels"]))
        field_counts = Counter(levels.values())
        total = sum(c["n_values"].values())
        out[cat] = {
            "n_outputs": c["n_outputs"], "identical_across_outputs": c["consistent"],
            "chain_complete_via_fhir": c["chain_complete"],
            "fields_by_level": {lv: field_counts[lv] for lv in [*LEVELS, "not recorded"] if field_counts[lv]},
            "values_by_level": {lv: round(c["n_values"][lv] / total, 3) for lv in LEVELS if c["n_values"][lv]},
            "field_levels": levels,
        }
    first = {}
    for o in outputs:
        for kind, levels in o.get("lineage", {}).items():
            first.setdefault(kind, levels)
    out["upstream_runs"] = {kind: {"fields_by_level": dict(Counter(levels.values())), "field_levels": levels}
                            for kind, levels in first.items()}
    return out
