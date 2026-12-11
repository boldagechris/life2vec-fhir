"""Traversable provenance graph over a FHIR bundle, plus manifest-only relationships (spec §9).

Every edge records its origin: ``fhir`` (an actual FHIR reference) or ``manifest`` (a
relationship FHIR R4 cannot carry adequately; see docs/fhir-mapping.md §8).
"""

from __future__ import annotations

import base64
import json
from collections import deque

from adapters.fhir import terminology as t


def key(resource: dict) -> str:
    return f"{resource['resourceType']}/{resource['id']}"


def _label(res: dict) -> str:
    rt = res["resourceType"]
    if rt == "DocumentReference":
        return res.get("type", {}).get("text") or "AI Model-Card"
    if rt == "Device":
        return next((n["name"] for n in res.get("deviceName", [])), "Device")
    if rt == "Provenance":
        return res.get("activity", {}).get("text", "Provenance")
    return res.get("title") or res.get("name") or rt


def _is_ai(res: dict) -> bool:
    return any(s.get("code") == "AIAST" and s.get("system") == t.CS_OBSERVATION_VALUE
               for s in res.get("meta", {}).get("security", []))


def manifest_payload(res: dict) -> dict | None:
    if res["resourceType"] != "DocumentReference" or not res.get("type", {}).get("text", "").startswith("AI execution manifest"):
        return None
    return json.loads(base64.b64decode(res["content"][0]["attachment"]["data"]))


def build_graph(bundle: dict) -> dict:
    resources = {key(e["resource"]): e["resource"] for e in bundle.get("entry", [])}
    nodes = [{"id": k, "resourceType": r["resourceType"], "label": _label(r), "ai_asserted": _is_ai(r),
              "profile": (r.get("meta", {}).get("profile") or [None])[0]} for k, r in resources.items()]
    edges: list[dict] = []

    def add(src, dst, rel, origin="fhir"):
        edges.append({"source": src, "target": dst, "relation": rel, "origin": origin})

    for k, r in resources.items():
        rt = r["resourceType"]
        if rt == "Provenance":
            for tgt in r.get("target", []):
                add(tgt["reference"], k, "generated-by")
            for a in r.get("agent", []):
                add(k, a["who"]["reference"], "associated-with")
            for e in r.get("entity", []):
                add(k, e["what"]["reference"], f"used:{e['role']}")
        for ext in r.get("extension", []):
            if ext["url"] == t.EXT_MODEL_CARD:
                add(k, ext["valueReference"]["reference"], "documented-by")
            if ext["url"] == t.EXT_RESEARCH_STUDY:
                add(k, ext["valueReference"]["reference"], "part-of-study")
        for rel in r.get("context", {}).get("related", []):
            add(k, rel["reference"], "related")
        if "subject" in r:
            add(k, r["subject"]["reference"], "about")
        for d in r.get("derivedFrom", []):
            add(k, d["reference"], "derived-from")
        for b in r.get("basis", []):
            add(k, b["reference"], "based-on")
        if r["resourceType"] in ("Observation", "RiskAssessment"):
            if "device" in r:
                add(k, r["device"]["reference"], "device")
            performers = r.get("performer", [])
            for p in performers if isinstance(performers, list) else [performers]:
                # R4 Observation.performer takes no Device: the IG uses the alternate-reference extension
                alt = next((e["valueReference"] for e in p.get("extension", [])
                            if e["url"] == t.EXT_ALTERNATE_REFERENCE), None)
                if alt or "reference" in p:
                    add(k, (alt or p)["reference"], "performed-by")

    # Manifest-only relationships: run inputs/outputs that have no FHIR element
    for k, r in resources.items():
        m = manifest_payload(r)
        if not m:
            continue
        for name, digest in m.get("output_checksums", {}).items():
            node = f"file:{name}@{digest[:12]}"
            nodes.append({"id": node, "resourceType": None, "label": f"{name} (sha256 {digest[:12]}…)",
                          "ai_asserted": False, "profile": None})
            add(k, node, "records-output", "manifest")
        if m.get("model"):
            add(k, f"model-checkpoint:{m['model']['checkpoint_sha256'][:12]}", "uses-checkpoint", "manifest")
    known = {n["id"] for n in nodes}
    for e in edges:
        if e["target"].startswith("model-checkpoint:") and e["target"] not in known:
            nodes.append({"id": e["target"], "resourceType": None, "label": "model checkpoint (model.pt)",
                          "ai_asserted": False, "profile": None})
            known.add(e["target"])
    return {"nodes": nodes, "edges": edges}


def trace_back(graph: dict, start: str, origins: tuple[str, ...] = ("fhir",)) -> list[str]:
    """Breadth-first walk from an output to everything it was derived from."""
    out: dict[str, list[dict]] = {}
    for e in graph["edges"]:
        if e["origin"] in origins:
            out.setdefault(e["source"], []).append(e)
    seen, queue = [start], deque([start])
    while queue:
        node = queue.popleft()
        for e in out.get(node, []):
            if e["relation"] in ("about", "part-of-study"):
                continue  # context, not derivation
            if e["target"] not in seen:
                seen.append(e["target"])
                queue.append(e["target"])
    return seen
