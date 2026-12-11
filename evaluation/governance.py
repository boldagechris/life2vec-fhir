"""Gap G-12 experiment (Phase 6): can existing R4 elements carry institutional responsibility,
access restrictions and regulatory authorisation for an AI output?

Variants of the demo resources are built with only base R4 elements and codes from the pinned
terminology package, then checked by the HL7 validator (L1) and by HAPI ``$validate`` (nothing
is stored). The organisation and the authorisation are placeholders, not real bodies or
approvals; the point is whether FHIR can say these things, not what a real approval contains.

Each variant isolates one requirement, so a validator issue can be attributed to it; a control
re-validates the unmodified resources, so issues they already had are not blamed on a variant.
"""

from __future__ import annotations

import copy
import json
import re
import tempfile
from pathlib import Path

from adapters.fhir import resources as r
from adapters.fhir import terminology as t
from provenance.graph import key

CS_CONFIDENTIALITY = "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"
CS_ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
RESTRICTED = {"system": CS_CONFIDENTIALITY, "code": "R", "display": "restricted"}
NOREUSE = {"system": CS_ACT_CODE, "code": "NOREUSE", "display": "no reuse beyond purpose of use"}
NORDSCLCD = {"system": CS_ACT_CODE, "code": "NORDSCLCD", "display": "no redisclosure without consent directive"}
RESCOMPT = {"system": CS_ACT_CODE, "code": "RESCOMPT", "display": "research project compartment"}
POLICY_URI = f"{t.ID_BASE}/policy/placeholder-data-access-authorisation"
# hl7.fhir.uv.security-label-ds4p#1.0.0 (draft) extensions on meta.security
DS4P = "http://hl7.org/fhir/uv/security-label-ds4p/StructureDefinition/"
EXT_LABEL_BASIS = DS4P + "extension-sec-label-basis"
EXT_LABEL_CLASSIFIER = DS4P + "extension-sec-label-classifier"
EXT_LABEL_RELATED = DS4P + "extension-sec-label-related-artifact"
# THO 7.5.0 has GDPRCONSENT as the only GDPR legal-basis code; registry research is not consent-based,
# so the basis can only be a project-local placeholder (gap G-28)
PLACEHOLDER_BASIS = {"system": f"{t.ID_BASE}/CodeSystem/legal-basis", "code": "placeholder-research-basis",
                     "display": "PLACEHOLDER: statutory basis for registry research (no HL7 code exists)"}


def _custodian() -> dict:
    o = r._base("Organization", r.rid("org", "placeholder-custodian"),
                "PLACEHOLDER data custodian (not a real organisation)", ai=False)
    o.update({"active": True, "name": "PLACEHOLDER data custodian (not a real organisation)",
              "type": [{"text": "data custodian / research data provider"}]})
    return o


def _authorisation(study: dict, custodian: dict, outputs: list[dict]) -> dict:
    c = r._base("Contract", r.rid("contract", "placeholder-authorisation"),
                "PLACEHOLDER data access authorisation (not a real approval)", ai=False)
    c.update({
        "identifier": [{"system": f"{t.ID_BASE}/identifier/authorisation", "value": "PLACEHOLDER-0001"}],
        "status": "executed",
        "issued": "2026-01-01T00:00:00+00:00",
        "applies": {"start": "2026-01-01", "end": "2027-12-31"},
        "subject": [r.ref(study)],
        "authority": [r.ref(custodian)],
        "title": "PLACEHOLDER research data access authorisation",
        "type": {"text": "research data access authorisation (placeholder)"},
        "scope": {"text": "use of registry-derived data within one approved project; aggregated results only may leave"},
        # term.offer is 1..1 in R4: a Contract is modelled as an offer between parties even when it is an authorisation
        "term": [{"text": "Use limited to the approved research purpose; micro-data may not leave the environment.",
                  "offer": {"text": "Access to registry-derived data for the approved project (placeholder)"},
                  "asset": [{"text": "AI outputs of the project", "typeReference": [r.ref(o) for o in outputs]}]}],
        # R4 legallyBinding[x] is Attachment or Reference only
        "legallyBindingAttachment": {"url": POLICY_URI, "title": "PLACEHOLDER authorisation document"},
    })
    return c


def variants(bundle: dict, roles: dict) -> dict[str, list[dict]]:
    """name -> resources that replace or extend the export (same ids replace)."""
    study, emb, prov = (copy.deepcopy(roles[k]) for k in ("study", "embeddings_doc", "prov_inference"))
    custodian = _custodian()

    responsible_study = copy.deepcopy(study)
    responsible_study["sponsor"] = r.ref(custodian)

    responsible_prov = copy.deepcopy(prov)
    for agent in responsible_prov["agent"]:
        if agent["type"]["coding"][0]["code"] == "assembler":
            agent["onBehalfOf"] = r.ref(custodian)
    responsible_prov["policy"] = [POLICY_URI]

    restricted = copy.deepcopy(emb)
    restricted["meta"]["security"] += [RESTRICTED, RESCOMPT, NOREUSE, NORDSCLCD]

    authorised_prov = copy.deepcopy(prov)
    authorisation = _authorisation(study, custodian, [emb])
    authorised_prov["entity"].append({"role": "source", "what": r.ref(authorisation)})

    from adapters.fhir.bundle import full_url

    justified = copy.deepcopy(emb)
    label = dict(RESTRICTED)
    label["extension"] = [
        {"url": EXT_LABEL_BASIS, "valueCoding": PLACEHOLDER_BASIS},
        {"url": EXT_LABEL_CLASSIFIER, "valueReference": r.ref(custodian)},
        # R4 RelatedArtifact has no Reference to a Contract (resource is canonical), so a URL it is
        {"url": EXT_LABEL_RELATED, "valueRelatedArtifact": {"type": "justification", "label": "authorisation",
                                                            "url": full_url(authorisation)}},
    ]
    justified["meta"]["security"] += [label, RESCOMPT]

    return {
        # Control: unmodified export resources, so issues caused by a variant can be told apart
        "control: unmodified export resources": [study, emb, prov],
        "responsibility: ResearchStudy.sponsor": [custodian, responsible_study],
        "responsibility: Provenance.agent.onBehalfOf + Provenance.policy": [custodian, responsible_prov],
        "access restriction: confidentiality R + research compartment + DS4P obligation/refrain labels": [restricted],
        "label basis: DS4P sec-label-basis/classifier/related-artifact on the R label": [custodian, authorisation, justified],
        "regulatory authorisation: Contract referenced as Provenance.entity": [custodian, authorisation, authorised_prov],
    }


def _entry_index(expression: list[str]) -> int | None:
    m = re.match(r"Bundle\.entry\[(\d+)\]", expression[0] if expression else "")
    return int(m.group(1)) if m else None


# Observation components that are counts of persons or events (statistical disclosure control)
COUNT_COMPONENTS = ("sample size", "events exposed", "events unexposed", "cluster size", "positive cases")


def output_control_screen(bundle: dict, min_cell: int = 3) -> dict:
    """How many exported Observations carry a person/event count below ``min_cell``.

    Statistics Denmark publishes a minimum of 3 observations per table cell for results leaving
    its research machines (see docs/security.md); the exact rule must be confirmed with them. This
    is a screen of the synthetic demo export, not an implementation of their disclosure control.
    """
    flagged = []
    counted = 0
    for e in bundle["entry"]:
        res = e["resource"]
        for c in res.get("component", []):
            label = c.get("code", {}).get("text", "")
            if label in COUNT_COMPONENTS:
                counted += 1
                v = c.get("valueQuantity", {}).get("value")
                if v is not None and v < min_cell:
                    flagged.append({"resource": key(res), "component": label, "value": v})
    return {"min_cell": min_cell, "count_components_checked": counted,
            "resources_with_small_cells": len({f["resource"] for f in flagged}),
            "small_cells": flagged,
            "note": "Per-person outputs (embeddings) are micro-data and could not leave at all; "
                    "only aggregate resources are screened here."}


def evaluate(bundle: dict, roles: dict, client=None) -> dict:
    from adapters.fhir.bundle import collection
    from adapters.fhir.validation import validate

    base = [e["resource"] for e in bundle["entry"]]
    built = variants(bundle, roles)
    files, layouts = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        for i, (name, extra) in enumerate(built.items()):
            replaced = {key(x) for x in extra}
            resources = [x for x in base if key(x) not in replaced] + extra
            path = Path(tmp) / f"g12-variant-{i}.json"
            path.write_text(json.dumps(collection(resources, f"g12/{i}")))
            files.append(path)
            layouts[path.name] = (name, [key(x) for x in resources], replaced)
        report = validate(files)

    results = {}
    for fname, (name, keys, changed) in layouts.items():
        issues = [i for i in report.issues if i.file == fname and i.severity != "information"]
        on_changed = [i for i in issues if (idx := _entry_index(i.expression)) is not None and keys[idx] in changed]
        results[name] = {
            "resources_changed_or_added": sorted(changed),
            "L1_errors_total": sum(i.severity in ("error", "fatal") for i in issues),
            "L1_issues_on_changed_resources": [
                {"severity": i.severity, "resource": keys[_entry_index(i.expression)], "message": i.message[:300]}
                for i in on_changed],
        }
        if client is not None and client.is_up():
            server = []
            for res in built[name]:
                resp = client.validate(res)
                server.append({"resource": key(res), "http": resp.status,
                               "errors": [x.get("diagnostics", "")[:300] for x in resp.issues()
                                          if x.get("severity") in ("error", "fatal")]})
            results[name]["hapi_validate"] = server
    return {"method": __doc__.split("\n\n")[1].replace("\n", " "),
            "validator": {"executed": report.executed, "validator": report.validator, "ig": report.ig},
            "variants": results, "output_control_screen": output_control_screen(bundle)}
