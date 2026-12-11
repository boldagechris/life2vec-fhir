"""Interoperability (Phase 6): does the exported record survive validation and a server, and can
a FHIR client navigate it with standard searches?

* L1: the official HL7 validator on the exported bundle and on the copy read back from HAPI.
  Issues are grouped by message pattern so the 100+ explained warnings stay countable.
* Round trip: every exported resource is read back from HAPI and compared with what was sent,
  ignoring server-managed ``meta`` fields and the order of security labels (HAPI reorders them).
* Navigation: standard FHIR searches a third-party client could issue without this project's
  code, including the IG's own discovery queries: ``Provenance?target=…&reason=AIAST``
  (requirements page; its HTTP status is recorded, see gap G-29, and ``agent-role`` is used
  instead), ``Provenance?agent=Device/…`` and ``Observation?device=Device/…`` (use case 3, output
  of a problematic model), plus ``_security`` and ``Device?identifier=``.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections import Counter
from pathlib import Path

from adapters.fhir import terminology as t
from adapters.fhir.server import HapiClient, fetch_bundle, strip_server_meta
from provenance.graph import _is_ai, key

from .completeness import leaves


def _pattern(message: str) -> str:
    """Message with ids, numbers and quoted values collapsed, for grouping."""
    m = re.sub(r"'[^']*'|\"[^\"]*\"", "'…'", message)
    m = re.sub(r"l2vf-[0-9a-f-]+", "<id>", m)
    return re.sub(r"\d+", "N", m)[:220]


def l1_summary(bundle_path: Path) -> dict:
    from adapters.fhir.validation import validate

    report = validate([bundle_path])
    if not report.executed:
        return {"executed": False, "note": report.to_json().get("note")}
    groups = Counter((i.severity, _pattern(i.message)) for i in report.issues if i.severity != "information")
    return {
        "executed": True, "validator": report.validator, "ig": report.ig,
        "errors": len(report.errors()),
        "warnings": sum(i.severity == "warning" for i in report.issues),
        "official_conformance_passed": report.passed, "project_gate_passed": report.gate_passed,
        "issue_groups": [{"severity": s, "pattern": p, "count": n} for (s, p), n in groups.most_common()],
    }


def _normalise(resource: dict) -> dict:
    r = strip_server_meta(resource)
    if not r.get("meta"):
        r.pop("meta", None)
    sec = r.get("meta", {}).get("security")
    if sec:
        r["meta"]["security"] = sorted(sec, key=lambda c: (c.get("system", ""), c.get("code", "")))
    return r


def roundtrip(local: dict, remote: dict) -> dict:
    remote_by_key = {key(e["resource"]): e["resource"] for e in remote["entry"]}
    differing = {}
    for e in local["entry"]:
        k = key(e["resource"])
        a, b = dict(leaves(_normalise(e["resource"]))), dict(leaves(_normalise(remote_by_key[k])))
        diff = sorted(p for p in a.keys() | b.keys() if a.get(p) != b.get(p))
        if diff:
            differing[k] = diff
    return {"resources": len(local["entry"]), "identical_after_normalisation": len(local["entry"]) - len(differing),
            "differing": differing,
            "normalisation": "server meta (versionId, lastUpdated, source) removed; security labels sorted"}


def navigation(local: dict, client: HapiClient) -> dict:
    resources = [e["resource"] for e in local["entry"]]
    ai_outputs = [key(r) for r in resources if _is_ai(r)]
    keys = {key(r) for r in resources}

    # The IG's discovery query uses ``reason``, which neither R4 core nor the IG package defines as a
    # search parameter (gap G-29): record what the server answers, then use agent-role, which R4 has
    ig_query = client._request("GET", f"Provenance?target={ai_outputs[0]}&reason={t.CS_OBSERVATION_VALUE}|AIAST")
    by_target = {}
    for out in ai_outputs:
        found = client.search("Provenance", target=out, **{"agent-role": f"{t.CS_AI_DEVICE_TYPE}|Artificial-Intelligence"})
        by_target[out] = {"provenance": len(found),
                          "ai_provenance": sum(t.PROFILE_AI_PROVENANCE in p.get("meta", {}).get("profile", []) for p in found)}
    labelled = {key(r) for rt in sorted({k.split("/")[0] for k in ai_outputs})
                for r in client.search(rt, _security=f"{t.CS_OBSERVATION_VALUE}|AIAST", _count=200)}
    # Model lookup by checkpoint hash: the identifier that ties FHIR to the file on disk
    model = next(r for r in resources if t.PROFILE_AI_DEVICE in r.get("meta", {}).get("profile", []))
    sha = next(i["value"] for i in model["identifier"] if i["system"] == t.SYS_SHA256)
    devices = client.search("Device", identifier=f"{t.SYS_SHA256}|{sha}")
    # Use case 3: everything a given model touched, found from the model alone
    ai_provs = [r for r in resources if t.PROFILE_AI_PROVENANCE in r.get("meta", {}).get("profile", [])]
    expected_by_agent = {key(p) for p in ai_provs if any(a["who"]["reference"] == key(model) for a in p["agent"])}
    found_by_agent = {key(p) for p in client.search("Provenance", agent=key(model))}
    expected_obs = {key(r) for r in resources if r["resourceType"] == "Observation"
                    and r.get("device", {}).get("reference") == key(model)}
    found_obs = {key(o) for o in client.search("Observation", device=key(model), _count=200)}
    return {
        "use_case_3_model_discovery": {
            "provenance_by_agent": {"expected_in_export": len(expected_by_agent),
                                    "found": len(found_by_agent & keys),
                                    "missing": sorted(expected_by_agent - found_by_agent)},
            "observation_by_device": {"expected_in_export": len(expected_obs), "found": len(found_obs & keys),
                                      "missing": sorted(expected_obs - found_obs)},
            "note": "Server-wide counts may be higher: other exports of the same model share its Device id (one "
                    "Device per model, AD-38), which is what this use case needs.",
        },
        "ig_discovery_query": {
            "query": "Provenance?target=<output>&reason=v3-ObservationValue|AIAST (requirements page)",
            "http_status": ig_query.status,
            "server_message": next((i.get("diagnostics", "")[:200] for i in ig_query.issues()), None),
        },
        "provenance_by_target": {
            "query": "Provenance?target=<output>&agent-role=AIdeviceTypeCS|Artificial-Intelligence",
            "outputs": len(ai_outputs),
            "with_ai_provenance": sum(v["ai_provenance"] > 0 for v in by_target.values()),
            "detail": by_target,
        },
        "security_search": {
            "ai_outputs_in_export": len(ai_outputs),
            "found_by_security_search": len(labelled & keys),
            "missing": sorted(set(ai_outputs) - labelled),
            "non_ai_resources_returned": sorted((labelled & keys) - set(ai_outputs)),
        },
        "device_by_checkpoint_identifier": {"matches": len(devices),
                                            "resolves_to_exported_device": [key(d) for d in devices] == [key(model)]},
    }


def evaluate(bundle_path: Path, client: HapiClient | None = None, run_validator: bool = True) -> dict:
    client = client or HapiClient()
    local = json.loads(bundle_path.read_text())
    out: dict = {"method": __doc__.split("\n\n")[1].replace("\n", " "), "bundle": str(bundle_path)}
    if run_validator:
        out["L1_export"] = l1_summary(bundle_path)
    if not client.is_up():
        out["server"] = {"available": False, "note": f"HAPI not reachable at {client.base}; round trip not evaluated"}
        return out
    remote = fetch_bundle(client, [key(e["resource"]) for e in local["entry"]])
    out["roundtrip"] = roundtrip(local, remote)
    out["navigation"] = navigation(local, client)
    if run_validator:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "server-bundle.json"
            # The validator needs a valid Bundle: server copies are complete resources, so only wrap them
            path.write_text(json.dumps({**remote, "id": local.get("id"), "meta": local.get("meta")}))
            out["L1_server_copy"] = l1_summary(path)
    return out
