"""FHIR-side views for the API, delegated to HAPI (the API is not a FHIR server).

The provenance graph of an output is built by *traversing HAPI*: follow every reference of each
resource and, in reverse, every Provenance that targets it.
"""

from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path

from adapters.fhir import terminology as t
from adapters.fhir.server import HapiClient
from provenance.checks import check_bundle
from provenance.graph import build_graph, key, trace_back

ENTRY_EXPR = re.compile(r"^Bundle\.entry\[\d+\]\.resource/\*(\w+)/([^*]+)\*/")


class HapiUnavailable(RuntimeError):
    pass


def _references(obj) -> list[str]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "reference" and isinstance(v, str):
                out.append(v)
            else:
                out += _references(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _references(v)
    return out


def labels(resource: dict) -> list[dict]:
    out = []
    for s in resource.get("meta", {}).get("security", []):
        ai = s.get("system") == t.CS_OBSERVATION_VALUE and s.get("code") == "AIAST"
        synthetic = s.get("system") == t.CS_ACT_REASON and s.get("code") == "HTEST"
        out.append({**s, "meaning": "AI asserted" if ai else "synthetic test data" if synthetic else None})
    return out


class FhirService:
    def __init__(self, client: HapiClient | None = None):
        self.client = client or HapiClient()

    def _require(self) -> None:
        if not self.client.is_up():
            raise HapiUnavailable(f"HAPI FHIR server not reachable at {self.client.base}")

    def read(self, ref: str) -> dict | None:
        self._require()
        resp = self.client.read(*ref.split("/", 1))
        return resp.body if resp.ok else None

    def provenance_for(self, ref: str) -> list[dict]:
        self._require()
        return self.client.search("Provenance", target=ref)

    def lineage_bundle(self, start: str, limit: int = 300) -> dict:
        """Collection bundle of everything reachable from ``start`` via references and reverse Provenance."""
        self._require()
        seen: dict[str, dict] = {}
        queue = deque([start])
        while queue and len(seen) < limit:
            ref = queue.popleft()
            if ref in seen:
                continue
            res = self.read(ref)
            if res is None:
                continue
            seen[ref] = res
            nxt = _references(res)
            if res["resourceType"] != "Provenance":
                nxt += [key(p) for p in self.client.search("Provenance", target=ref)]
            queue.extend(n for n in nxt if n not in seen)
        return {"resourceType": "Bundle", "type": "collection",
                "entry": [{"fullUrl": f"{self.client.base}/{k}", "resource": r} for k, r in seen.items()]}

    def graph(self, start: str) -> dict:
        bundle = self.lineage_bundle(start)
        g = build_graph(bundle)
        g["start"] = start
        g["trace"] = trace_back(g, start)
        g["source"] = f"HAPI FHIR traversal from {self.client.base}"
        return g


def validation_for(ref: str, export_bundle_path: Path | None, store=None) -> dict:
    """L1 issues recorded for this resource when its export bundle was validated, and L2 rules
    re-evaluated on that export. Both refer to the exported (pre-publication) bundle."""
    if export_bundle_path is None:
        return {"available": False, "note": "resource not found in any local export bundle"}
    bundle = json.loads(export_bundle_path.read_text())
    report_path = export_bundle_path.with_name("validation-report.json")
    l1 = None
    if report_path.exists():
        rep = json.loads(report_path.read_text())["L1_hl7_validator"]
        issues = []
        for i in rep["issues"]:
            m = next((ENTRY_EXPR.match(e) for e in i.get("expression", []) if ENTRY_EXPR.match(e)), None)
            if m and f"{m.group(1)}/{m.group(2)}" == ref:
                issues.append({"severity": i["severity"], "message": i["message"], "expression": i["expression"]})
        l1 = {"executed": rep["executed"], "validator": rep["validator"], "ig": rep["ig"], "validated_at": rep["ended_at"],
              "bundle_official_conformance_passed": rep["official_conformance_passed"],
              "bundle_gate_passed": rep["gate_passed"], "issues": issues,
              "errors": sum(i["severity"] in ("error", "fatal") for i in issues),
              "warnings": sum(i["severity"] == "warning" for i in issues)}
    l2 = check_bundle(bundle, store)
    return {"available": True, "export": export_bundle_path.parent.name,
            "L1_hl7_validator": l1 or {"executed": False, "note": "export bundle has not been validated"},
            "L2_application_rules": {"violations": [v for v in l2["violations"] if v["resource"] == ref],
                                     "bundle_passed": l2["passed"]},
            "note": "Validation refers to the exported bundle before publication; the HAPI copy is shown as stored."}
