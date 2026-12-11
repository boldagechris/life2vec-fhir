"""Conformance to the AI Transparency IG's *narrative* requirements (1.0.0, requirements page).

The HL7 validator checks the profiles; most of the IG's obligations are prose. Each normative
statement is checked here against an export, citing the text and its level. Which resources are
"AI-influenced" comes from the lineage (what the AI produced, or influenced as with source
statistics whose test an AI chose), never from the labels themselves, so the label check is not
circular.
"""

from __future__ import annotations

import json
from pathlib import Path

from adapters.fhir import terminology as t
from provenance.graph import key

IG_PAGE = "https://hl7.org/fhir/uv/aitransparency/en/requirements.html"
AI_ROLES = ("embeddings_doc", "risk_assessment", "risk_finding")
AI_ROLE_LISTS = ("ai_findings", "hypotheses", "source_statistics", "patient_risks")
PACKAGE = Path(__file__).resolve().parents[1] / "var" / "fhir-package-cache" / "packages" / \
    "hl7.fhir.uv.aitransparency#1.0.0" / "package"


def ai_influenced(roles: dict) -> set[str]:
    out = {key(roles[r]) for r in AI_ROLES if r in roles}
    for r in AI_ROLE_LISTS:
        out |= {key(x) for x in roles.get(r, [])}
    return out


def _codes(res: dict, element: str) -> set[str]:
    return {c.get("code") for c in res.get("meta", {}).get(element, [])}


def _is_ai_prov(res: dict) -> bool:
    return res["resourceType"] == "Provenance" and t.PROFILE_AI_PROVENANCE in res.get("meta", {}).get("profile", [])


def _must_support(profile: str) -> list[str]:
    sd = json.loads((PACKAGE / f"StructureDefinition-{profile}.json").read_text())
    return sorted({e["path"].split(".", 1)[1] for e in sd["differential"]["element"]
                   if e.get("mustSupport") and "." in e["path"] and e["path"].count(".") == 1})


def check(bundle: dict, roles: dict) -> list[dict]:
    resources = {key(e["resource"]): e["resource"] for e in bundle["entry"]}
    influenced = ai_influenced(roles) & resources.keys()
    provs = [r for r in resources.values() if r["resourceType"] == "Provenance"]
    ai_provs = [p for p in provs if _is_ai_prov(p)]
    rows = []

    def row(rid, level, quote, passed, detail, how="automated"):
        rows.append({"id": rid, "level": level, "requirement": quote, "result": passed, "detail": detail, "check": how})

    missing = sorted(k for k in influenced if "AIAST" not in _codes(resources[k], "security"))
    row("LABEL", "SHALL", "Any Resource SHALL have the code AIAST in .meta.security ... influenced by AI in any way "
        "SHALL carry the appropriate label", not missing,
        f"{len(influenced) - len(missing)}/{len(influenced)} AI-influenced resources labelled" +
        (f"; missing: {missing[:5]}" if missing else ""))
    extra = sorted(k for k, r in resources.items() if "AIAST" in _codes(r, "security") and k not in influenced)
    row("LABEL-SCOPE", "consistency", "A label identifies the Resource or element that AI produced or manipulated",
        not extra, f"{len(extra)} labelled resources outside the AI-influenced set" + (f": {extra[:5]}" if extra else ""))
    tagged = sorted(k for k, r in resources.items() if "AIAST" in _codes(r, "tag"))
    row("NO-TAG", "guidance", "Refrain from using Tag, use Label (FHIR-54707, changes page)", not tagged,
        f"{len(tagged)} resources with AIAST in meta.tag")

    unprofiled = sorted(key(p) for p in provs if not _is_ai_prov(p)
                        and any(tg["reference"] in influenced for tg in p.get("target", [])))
    row("PROV-PROFILE", "SHALL", "When Provenance is recorded, it SHALL conform to the AI Provenance profile",
        not unprofiled, f"{len(provs) - len(unprofiled)}/{len(provs)} Provenance either AI-Provenance or about "
        "resources that are not AI-influenced; conformance itself is checked by the HL7 validator (L1)" +
        (f"; not AI-Provenance: {unprofiled[:5]}" if unprofiled else ""))
    bad_targets = sorted({tg["reference"] for p in ai_provs for tg in p["target"]
                          if tg["reference"] in resources and "AIAST" not in _codes(resources[tg["reference"]], "security")})
    row("PROV-TARGET", "SHALL", "... and the Resources it targets SHALL still carry the AIAST label",
        not bad_targets, f"{len(ai_provs)} AI-Provenance; unlabelled targets: {len(bad_targets)}")

    ai_devices = [r for r in resources.values() if t.PROFILE_AI_DEVICE in r.get("meta", {}).get("profile", [])]
    wrong = sorted(key(d) for d in ai_devices
                   if not any(c.get("code") == "Artificial-Intelligence" and c.get("system") == t.CS_AI_DEVICE_TYPE
                              for c in d.get("type", {}).get("coding", [])))
    row("DEVICE-TYPE", "MUST", "The Device.type MUST be Artificial-Intelligence", not wrong,
        f"{len(ai_devices) - len(wrong)}/{len(ai_devices)} AI-Devices")
    agents_ok = all(t.PROFILE_AI_DEVICE in resources.get(a["who"]["reference"], {}).get("meta", {}).get("profile", [])
                    for p in ai_provs for a in p["agent"]
                    if any(c.get("code") == "Artificial-Intelligence" for r in a.get("role", []) for c in r["coding"]))
    row("AI-AGENT", "SHALL (profile)", "AI system = Provenance.agent ... described with a Device conforming to "
        "AIDevice, identified with the role of Artificial-Intelligence", agents_ok,
        "every agent with the Artificial-Intelligence role resolves to an AI-Device in the export")

    framework = {key(roles[r]) for r in ("model_card", "analysis_manifest", "inference_manifest") if r in roles}
    without_inputs = [key(p) for p in ai_provs
                      if not any(e["what"]["reference"] not in framework and e["role"] == "source" for e in p["entity"])]
    prompts = sum(1 for p in ai_provs for e in p["entity"]
                  if t.AIT + "AI-InputPrompt" in resources.get(e["what"]["reference"], {}).get("meta", {}).get("profile", []))
    row("INPUTS", "SHOULD", "inputs SHOULD be captured using a Input-Prompt DocumentReference linked through the "
        "Provenance, but when specific clinical data is involved those Resources would be indicated as additional "
        "Provenance.entity", not without_inputs,
        f"{len(ai_provs) - len(without_inputs)}/{len(ai_provs)} AI-Provenance cite input data as entities "
        f"({prompts} Input-Prompt DocumentReferences: the model takes no prompt)")
    card_role = all(e["role"] == "derivation" for p in ai_provs for e in p["entity"]
                    if t.PROFILE_AI_MODELCARD in resources.get(e["what"]["reference"], {}).get("meta", {}).get("profile", []))
    row("MODELCARD-ROLE", "SHALL (profile)", "Model-Card = Provenance.entity with a role of derivation", card_role,
        "model card entities use role derivation")

    ms = _must_support("AI-Device")
    coverage = {key(d): sorted(set(ms) - set(d)) for d in ai_devices}
    row("DEVICE-MS", "Must Support", f"AI-Device Must Support elements: {', '.join(ms)}", None,
        "; ".join(f"{k.split('/')[1][:13]}… lacks {', '.join(v) or 'nothing'}" for k, v in coverage.items()),
        "informational: populate when known")

    inline = sum(1 for r in resources.values() if "inline-sec-label" in json.dumps(r))
    row("INLINE", "MAY", "Any Resource element MAY also have the element-level extension inline-sec-label", None,
        f"{inline} resources use element-level labels (all AI outputs here are AI-produced as a whole)",
        "informational")
    row("CONSUMER", "SHALL NOT", "a Consumer SHALL NOT rely on the absence of Provenance to conclude that AI was not "
        "involved", None, "research UI shows the AIAST badge from meta.security (frontend/src/components.tsx AiBadge; "
        "api/fhir_service.py labels()), not from Provenance", "by inspection")
    row("SENSITIVE", "SHOULD", "The Input Prompt and Context might contain sensitive information ... SHOULD be "
        "protected accordingly", None, "synthetic data only; the local HAPI server has no access control "
        "(docs/security.md); required before any non-local deployment", "by inspection")
    return rows


def evaluate(bundle_path: Path, roles: dict) -> dict:
    rows = check(json.loads(bundle_path.read_text()), roles)
    failed = [r["id"] for r in rows if r["result"] is False]
    return {"ig": "hl7.fhir.uv.aitransparency#1.0.0", "page": IG_PAGE, "bundle": str(bundle_path),
            "checks": rows, "failed": failed}
