"""L2: application-specific provenance rules, stricter than FHIR/IG conformance (L1).

These are project requirements, not HL7 requirements; a bundle can conform to the IG and
still fail here (e.g. an AI-Provenance target that does not resolve passes ``ai-target-aiast``).
"""

from __future__ import annotations

import base64
import csv
import hashlib
import json
from pathlib import Path

from adapters.fhir import terminology as t
from adapters.fhir.experimental_profiles import AI_OUTPUT_TYPES, profile_url

from .graph import build_graph, key, manifest_payload, trace_back
from .manifest import ManifestStore, parse

EXPECTED_TYPES = {"Device", "DocumentReference", "Provenance", "Group", "ResearchStudy", "Observation",
                  "RiskAssessment"}
CORE_PROFILE_PREFIX = "http://hl7.org/fhir/StructureDefinition/"
EXPERIMENTAL_PROFILES = {profile_url(rt) for rt in AI_OUTPUT_TYPES}

RULES = {
    "L2-TYPE": "Only expected resource types are present",
    "L2-REF": "Every reference resolves inside the bundle, or to an input record listed in the checksum-verified "
              "dataset (synthea-clinical/1: Synthea patients and their events, loaded on the server)",
    "L2-PROFILE": "Every declared profile is a known AI Transparency IG, experimental project or core profile",
    "L2-AIAST-PROFILE": "Every AIAST-labelled resource claims the experimental AI-output profile, so L1 enforces the label",
    "L2-SYNTHETIC": "Every resource carries the HTEST (synthetic/test data) security label",
    "L2-AIAST-TARGET": "Every AI-Provenance target resolves and carries AIAST",
    "L2-AIAST-COVERED": "Every AIAST-labelled resource is the target of an AI-Provenance",
    "L2-AI-AGENT": "Every AI agent is an AI-Device, and every AI-Provenance names a pretrained model with a resolvable "
                   "AI-ModelCard (AI components fitted within the run need no card)",
    "L2-TRAINING": "Every pretrained AI-Device (one with a model card) is the target of a training Provenance that used a dataset",
    "L2-MANIFEST": "Every execution-manifest document is complete and matches its recorded SHA-256",
    "L2-TRACE": "Every AI output traces back to model, training, preprocessing, dataset and data generation",
}


def _security(res: dict, code: str) -> bool:
    return any(s.get("code") == code for s in res.get("meta", {}).get("security", []))


def _references(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "reference" and isinstance(v, str):
                yield path, v
            else:
                yield from _references(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _references(v, f"{path}[{i}]")


def _is_ai_provenance(res: dict) -> bool:
    return res["resourceType"] == "Provenance" and t.PROFILE_AI_PROVENANCE in res.get("meta", {}).get("profile", [])


def dataset_inputs(resources: dict[str, dict], store: ManifestStore | None) -> set[str]:
    """``Type/id`` of the input records of the bundle's dataset that live outside the bundle (the
    Synthea Patients and their event resources). Read from the dataset only after its checksum is
    verified; empty for datasets without such inputs or when no manifest store is available."""
    from data.synthetic.generator import verify

    from .environment import REPO_ROOT

    doc = next((r for r in resources.values() if r["resourceType"] == "DocumentReference"
                and r.get("type", {}).get("text") == "Synthetic dataset manifest"), None)
    if doc is None or store is None:
        return set()
    ds = json.loads(base64.b64decode(doc["content"][0]["attachment"]["data"]))
    if ds.get("schema_version") != "synthea-clinical/1":
        return set()
    generation = next((m for m in reversed(store.find(kind="data-generation"))
                       if m.dataset.checksum_sha256 == ds["checksum"]["value"]), None)
    if generation is None:
        return set()
    path = Path(generation.outputs["dataset_dir"])
    path = path if path.is_absolute() else REPO_ROOT / path
    verify(path)  # raises if any table differs from the manifest
    refs = {f"Patient/{row['SYNTHEA_ID']}" for row in csv.DictReader((path / "person_map.csv").open())}
    for table in ("encounters", "conditions", "medications", "procedures", "immunizations"):
        refs |= {row["RESOURCE_ID"] for row in csv.DictReader((path / f"{table}.csv").open())}
    return refs


def check_bundle(bundle: dict, store: ManifestStore | None = None) -> dict:
    resources = {key(e["resource"]): e["resource"] for e in bundle.get("entry", []) if "resource" in e}
    inputs = dataset_inputs(resources, store)
    violations: list[dict] = []

    def fail(rule: str, where: str, message: str):
        violations.append({"rule": rule, "resource": where, "message": message})

    for k, r in resources.items():
        if r["resourceType"] not in EXPECTED_TYPES:
            fail("L2-TYPE", k, f"unexpected resource type {r['resourceType']}")
        for path, reference in _references(r):
            if reference not in resources and reference not in inputs:
                fail("L2-REF", k, f"{path} -> {reference} does not resolve")
        for profile in r.get("meta", {}).get("profile", []):
            if (profile not in t.IG_PROFILES and profile not in EXPERIMENTAL_PROFILES
                    and not profile.startswith(CORE_PROFILE_PREFIX)):
                fail("L2-PROFILE", k, f"unknown profile {profile}")
        if not _security(r, "HTEST"):
            fail("L2-SYNTHETIC", k, "missing HTEST security label")

    ai_targets: set[str] = set()
    for k, p in resources.items():
        if not _is_ai_provenance(p):
            continue
        for tgt in p.get("target", []):
            ai_targets.add(tgt["reference"])
            res = resources.get(tgt["reference"])
            if res is None:
                fail("L2-AIAST-TARGET", k, f"target {tgt['reference']} does not resolve")
            elif not _security(res, "AIAST"):
                fail("L2-AIAST-TARGET", k, f"target {tgt['reference']} lacks the AIAST label")
        ai_agents = [a for a in p.get("agent", [])
                     if any(c.get("code") == "Artificial-Intelligence" for role in a.get("role", [])
                            for c in role.get("coding", []))]
        if not ai_agents:
            fail("L2-AI-AGENT", k, "no agent with role Artificial-Intelligence")
        pretrained = 0
        for a in ai_agents:
            device = resources.get(a["who"]["reference"])
            if device is None or t.PROFILE_AI_DEVICE not in device.get("meta", {}).get("profile", []):
                fail("L2-AI-AGENT", k, f"AI agent {a['who']['reference']} is not an AI-Device in the bundle")
                continue
            cards = [e["valueReference"]["reference"] for e in device.get("extension", []) if e["url"] == t.EXT_MODEL_CARD]
            if not cards:
                continue  # an AI component fitted within the run (documented by the run's manifest)
            pretrained += 1
            if not any(t.PROFILE_AI_MODELCARD in resources.get(c, {}).get("meta", {}).get("profile", []) for c in cards):
                fail("L2-AI-AGENT", key(device), "AI-Device has no resolvable AI-ModelCard")
            trained = [q for q in resources.values() if q["resourceType"] == "Provenance" and not _is_ai_provenance(q)
                       and any(tg["reference"] == key(device) for tg in q.get("target", []))
                       and any(e["role"] == "source" for e in q.get("entity", []))]
            if not trained:
                fail("L2-TRAINING", key(device), "no training Provenance with a source dataset targets this model")
        if ai_agents and not pretrained:
            fail("L2-AI-AGENT", k, "no AI agent is a pretrained model with a model card")

    for k, r in resources.items():
        if _security(r, "AIAST") and k not in ai_targets:
            fail("L2-AIAST-COVERED", k, "AIAST-labelled resource is not the target of any AI-Provenance")
        if (_security(r, "AIAST") or k in ai_targets) and r["resourceType"] in AI_OUTPUT_TYPES \
                and profile_url(r["resourceType"]) not in r.get("meta", {}).get("profile", []):
            fail("L2-AIAST-PROFILE", k, f"AI output does not claim {profile_url(r['resourceType'])}")

    for k, r in resources.items():
        try:
            payload = manifest_payload(r)
        except (KeyError, ValueError) as exc:
            fail("L2-MANIFEST", k, f"unreadable manifest attachment: {exc}")
            continue
        if payload is None:
            continue
        try:
            m = parse(payload)
        except ValueError as exc:
            fail("L2-MANIFEST", k, f"incomplete execution manifest: {str(exc).splitlines()[0]}")
            continue
        data = base64.b64decode(r["content"][0]["attachment"]["data"])
        recorded = next((i["value"] for i in r.get("identifier", []) if i["system"] == t.SYS_SHA256), None)
        if hashlib.sha256(data).hexdigest() != recorded:
            fail("L2-MANIFEST", k, "manifest bytes do not match the recorded SHA-256 identifier")
        if store is not None and store.path(m.run_id).exists() and store.sha256(m.run_id) != recorded:
            fail("L2-MANIFEST", k, f"manifest differs from the immutable record {store.path(m.run_id)}")

    # Resources whose AI involvement is only as informant (the AI chose what to compute, not the values)
    authored = {tg["reference"] for p in resources.values() if _is_ai_provenance(p)
                for tg in p.get("target", [])
                if any(any(c.get("code") == "Artificial-Intelligence" for role in a.get("role", [])
                           for c in role.get("coding", []))
                       and a.get("type", {}).get("coding", [{}])[0].get("code") != "informant"
                       for a in p.get("agent", []))}
    graph = build_graph(bundle)
    for k, r in resources.items():
        if not _security(r, "AIAST"):
            continue
        reached = [resources[n] for n in trace_back(graph, k) if n in resources]
        texts = {x.get("type", {}).get("text") for x in reached if x["resourceType"] == "DocumentReference"}
        activities = {x.get("activity", {}).get("text", "") for x in reached if x["resourceType"] == "Provenance"}
        required = {
            "AI-Device": any(t.PROFILE_AI_DEVICE in x.get("meta", {}).get("profile", []) for x in reached),
            "inference manifest": k not in authored or "AI execution manifest (inference)" in texts,
            "training provenance": any(a.startswith("model training") for a in activities),
            "training manifest": "AI execution manifest (training)" in texts,
            "preprocessing specification": "Tokenisation and vocabulary specification" in texts,
            "dataset documentation": "Synthetic dataset manifest" in texts,
            "data-generation provenance": any(a.startswith("synthetic data generation") for a in activities),
        }
        missing = [name for name, ok in required.items() if not ok]
        if missing:
            fail("L2-TRACE", k, f"lineage incomplete, cannot reach: {', '.join(missing)}")

    return {"rules_checked": RULES, "violations": violations, "passed": not violations}
