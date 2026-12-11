"""Builders for FHIR R4 resources as plain dicts. Conformance is checked by the HL7 validator."""

from __future__ import annotations

import base64
import html
import json
import uuid

from . import terminology as t

SYNTHETIC_NOTICE = "SYNTHETIC research prototype data - not about real persons."


def rid(*parts: str) -> str:
    """Deterministic resource id (same inputs -> same id, so re-export is idempotent)."""
    return "l2vf-" + str(uuid.uuid5(uuid.NAMESPACE_URL, "life2vec-fhir/" + "/".join(parts)))


def ref(resource: dict) -> dict:
    return {"reference": f"{resource['resourceType']}/{resource['id']}"}


def _base(resource_type: str, id_: str, summary: str, *, ai: bool, profile: str | None = None) -> dict:
    security = [dict(t.AIAST)] if ai else []
    security.append(dict(t.HTEST))
    meta = {"security": security}
    if ai and profile is None:
        # Experimental project profile making AIAST 1..1 Must Support (gap G-22); not an HL7 profile
        from .experimental_profiles import profile_url

        profile = profile_url(resource_type)
    if profile:
        meta["profile"] = [profile]
    # quote=False: quotes need no escaping in XHTML text, and HAPI rewrites &#x27; to ' on storage
    div = (f"<div xmlns=\"http://www.w3.org/1999/xhtml\"><p><b>{html.escape(SYNTHETIC_NOTICE, quote=False)}</b></p>"
           f"<p>{html.escape(summary, quote=False)}</p></div>")
    return {"resourceType": resource_type, "id": id_, "meta": meta, "text": {"status": "generated", "div": div}}


def _attachment(content_type: str, data: bytes, title: str) -> dict:
    # Attachment.hash is SHA-1 in R4 and deliberately not used (AD-6); SHA-256 goes in identifiers.
    return {"contentType": content_type, "data": base64.b64encode(data).decode(), "size": len(data), "title": title}


def _sha_identifier(sha256: str) -> dict:
    return {"system": t.SYS_SHA256, "value": sha256}


def software_device(key: str, name: str, version: str, description: str, *, dirty: bool = False) -> dict:
    """Non-AI software that performed a step (generator, preprocessing/training pipeline).

    ``version`` is a release or a git commit; ``dirty`` marks a worktree with uncommitted changes,
    recorded separately so the commit stays an exact, searchable value."""
    shown = f"{version}{' (uncommitted changes)' if dirty else ''}"
    d = _base("Device", rid("device", key, version + ("+dirty" if dirty else "")),
              f"Software: {name} {shown}. {description}", ai=False)
    versions = [{"value": version}]
    if dirty:
        versions.append({"type": {"text": "worktree"}, "value": "uncommitted changes"})
    d.update({
        "status": "active",
        "deviceName": [{"name": name, "type": "user-friendly-name"}],
        "type": {"text": "Software (non-AI pipeline component)"},
        "version": versions,
        "note": [{"text": description}],
    })
    return d


def document(key: str, type_text: str, description: str, payload: bytes, *, content_type: str = "application/json",
             title: str, date: str, sha256: str | None = None, run_id: str | None = None, ai: bool = False,
             subject: dict | None = None, study: dict | None = None, related: list[dict] | None = None) -> dict:
    """DocumentReference for a dataset manifest, execution manifest, preprocessing spec or model output."""
    d = _base("DocumentReference", rid("doc", key), f"{type_text}: {description}", ai=ai)
    identifiers = []
    if run_id:
        identifiers.append({"system": t.SYS_RUN_ID, "value": run_id})
    if sha256:
        identifiers.append(_sha_identifier(sha256))
    d.update({
        "identifier": identifiers,
        "status": "current",
        "type": {"text": type_text},
        "date": date,
        "description": description,
        "content": [{"attachment": _attachment(content_type, payload, title)}],
    })
    if not identifiers:
        del d["identifier"]
    if subject:
        d["subject"] = subject
    # The workflow-researchStudy extension is not allowed on DocumentReference in R4 core 4.0.1 (only in
    # the later extensions pack), so the study is linked through context.related (gap G-20).
    related = [*(related or []), *([study] if study else [])]
    if related:
        d["context"] = {"related": related}
    return d


def model_card(key: str, markdown: str, version: str) -> dict:
    """Keyed by the checkpoint, so it holds facts about the model only: no run ids, dates or links to
    run manifests, which a reproduction of the same checkpoint would otherwise overwrite (gap G-26).
    The runs behind the card are linked by a run-scoped Provenance targeting it."""
    d = _base("DocumentReference", rid("modelcard", key), f"Model card for {version}", ai=False,
              profile=t.PROFILE_AI_MODELCARD)
    d.update({
        "identifier": [{"system": t.SYS_MODEL_VERSION, "value": version}],
        "status": "current",
        "type": {"coding": [{"system": t.CS_AI_INPUTS, "code": "AIModelCard"}]},
        "category": [{"coding": [{"system": t.CS_AI_INPUTS, "code": "AIModelCardMarkdownFormat",
                                   "display": "Markdown Format"}]}],
        "description": f"Model card (Hugging Face-style Markdown) for {version}",
        "content": [{"attachment": _attachment("text/markdown", markdown.encode(), "model-card.md")}],
    })
    return d


# Device.contact: "contact details for an organization or a particular human that is responsible for the
# device ... used for troubleshooting". Device.url ("network address on which the device may be contacted
# directly"), Device.safety (safety characteristics of a medical device) and Device.owner (an Organization)
# are Must Support in AI-Device but do not apply to these models, so they stay empty (gap G-32).
SUPPORT_CONTACT = [{"system": "url", "value": "https://github.com/boldagechris/life2vec-fhir/issues"}]


def ai_device(model_info: dict, card: dict, *, developer: str, deterministic: bool, upstream_commit: str,
              non_health_inputs: bool = True) -> dict:
    """Keyed by the checkpoint hash: one Device per distinct model, whichever run produced it. Facts
    about a training run (when, with which life2vec-fhir commit) belong to that run's Provenance and
    its pipeline agent, not here, or a reproduction would overwrite them (gap G-26). Hence no
    ``manufactureDate``, although AI-Device marks it Must Support."""
    hp = model_info["hparams"]
    d = _base("Device", rid("model", model_info["checkpoint_sha256"]),
              f"AI model {model_info['version']}: {model_info['architecture']}", ai=False,
              profile=t.PROFILE_AI_DEVICE)
    kinds = [
        ("Foundation-Models", "Self-supervised transformer over life-event sequences (population foundation model, toy scale)"),
        ("Deterministic-AI" if deterministic else "Non-Deterministic-AI",
         "Bit-identical outputs verified for repeated inference on the same platform and package versions"
         if deterministic else "Outputs not verified to be repeatable"),
        ("Population-Health-and-Operations", "Population-level research use"),
        ("AI-for-Structured-Clinical-Data",
         "Structured health events; NOTE: also consumes non-health registry data (labour, education, income, "
         "residence) for which AIdeviceTypeCS has no code (gap G-02)" if non_health_inputs else
         "Coded clinical events (SNOMED CT, ICD-10, CDT, RxNorm, CVX)"),
    ]
    d["extension"] = [{"url": t.EXT_AI_KIND, "valueCodeableConcept": {"coding": [t.ai_kind(c)], "text": txt}}
                      for c, txt in kinds]
    d["extension"].append({"url": t.EXT_MODEL_CARD, "valueReference": ref(card)})
    # The upstream commit defines the architecture the checkpoint needs, so it is a model fact
    versions = [{"type": {"text": "model"}, "value": model_info["version"]},
                {"type": {"text": "life2vec-light commit"}, "value": upstream_commit}]
    d.update({
        "identifier": [{"system": t.SYS_MODEL_VERSION, "value": model_info["version"]},
                       _sha_identifier(model_info["checkpoint_sha256"])],
        "status": "active",
        "manufacturer": developer,
        "deviceName": [{"name": model_info["name"], "type": "model-name"},
                       {"name": model_info["version"], "type": "other"}],
        "modelNumber": "life2vec-light TransformerEncoder (Performer, MLM+SOP)",
        "contact": SUPPORT_CONTACT,
        "type": {"coding": [dict(t.AI_ROLE)]},
        "version": versions,
        "property": [{"type": {"text": k}, "valueQuantity": [{"value": hp[k]}]}
                     for k in ("n_encoders", "hidden_size", "n_heads", "max_length", "vocab_size")]
        + [{"type": {"text": "n_parameters"}, "valueQuantity": [{"value": model_info["n_parameters"]}]}],
    })
    return d


def ai_component_device(key: str, name: str, version: str, description: str, kinds: list[tuple[str, str]],
                        developer: str, model_number: str) -> dict:
    """AI-Device for learned components fitted within a run (clustering, outcome probes). The IG
    counts "any computer-based logic that touches health data in a way that might impact the
    confidence in the data" as AI. No model card: the fitted parameters live in the run's manifest."""
    d = _base("Device", rid("device", key, version), f"AI component: {name} {version}. {description}", ai=False,
              profile=t.PROFILE_AI_DEVICE)
    d["extension"] = [{"url": t.EXT_AI_KIND, "valueCodeableConcept": {"coding": [t.ai_kind(c)], "text": txt}}
                      for c, txt in kinds]
    d.update({
        "identifier": [{"system": t.SYS_MODEL_VERSION, "value": f"{key}-{version}"}],
        "status": "active",
        "manufacturer": developer,
        "deviceName": [{"name": name, "type": "model-name"}],
        "modelNumber": model_number,
        "type": {"coding": [dict(t.AI_ROLE)]},
        "version": [{"value": version}],
        "contact": SUPPORT_CONTACT,
    })
    return d


def group(dataset_id: str, n: int) -> dict:
    g = _base("Group", rid("group", dataset_id), f"Synthetic population {dataset_id} ({n} persons)", ai=False)
    g.update({"identifier": [{"system": t.SYS_DATASET_ID, "value": dataset_id}], "type": "person", "actual": False,
              "name": f"Synthetic population {dataset_id}", "quantity": n,
              "characteristic": [{"code": {"text": "synthetic population"}, "valueBoolean": True, "exclude": False}]})
    return g


def research_study(dataset_id: str, objectives: list[str], description: str, enrollment: dict) -> dict:
    # Keyed by dataset: enrollment points at that dataset's cohort, so one shared id would let one
    # export overwrite another's enrollment (caught by L2-REF on a server round trip)
    s = _base("ResearchStudy", rid("study", dataset_id), f"Research context for life2vec-fhir ({dataset_id})", ai=False)
    s.update({"title": "life2vec-fhir: AI transparency for population foundation models (synthetic data)",
              "status": "active", "description": description, "enrollment": [enrollment],
              "objective": [{"name": o} for o in objectives]})
    return s


def provenance(key: str, *, targets: list[dict], occurred: tuple[str, str], recorded: str, activity_text: str,
               agents: list[dict], entities: list[tuple[str, dict]], ai: bool) -> dict:
    """Base Provenance, or AI-Provenance when ``ai`` (targets must then carry AIAST)."""
    p = _base("Provenance", rid("prov", key), f"Provenance: {activity_text}", ai=False,
              profile=t.PROFILE_AI_PROVENANCE if ai else None)
    reasons = [{"coding": [dict(t.AIAST)]}] if ai else []
    reasons.append({"coding": [dict(t.HRESCH)]})
    p.update({
        "target": targets,
        "occurredPeriod": {"start": occurred[0], "end": occurred[1]},
        "recorded": recorded,
        "reason": reasons,
        "activity": {"coding": [dict(t.CREATE)], "text": activity_text},
        "agent": agents,
        "entity": [{"role": role, "what": what} for role, what in entities],
    })
    return p


def ai_agent(model_device: dict, code: str = "author") -> dict:
    """``informant`` when the AI shaped what was done (e.g. which test to run) without producing the
    recorded values; ``author`` when it produced them."""
    return {"type": t.participant(code), "role": [{"coding": [dict(t.AI_ROLE)]}], "who": ref(model_device)}


def performer_device(device: dict, display: str) -> dict:
    """R4 Observation.performer cannot reference a Device. The IG's own example (Observation-glasgow)
    uses the alternate-reference extension, with a display (gap G-25)."""
    return {"extension": [{"url": t.EXT_ALTERNATE_REFERENCE, "valueReference": ref(device)}], "display": display}


def software_agent(device: dict, code: str = "performer") -> dict:
    return {"type": t.participant(code), "who": ref(device)}


def json_bytes(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


UCUM = "http://unitsofmeasure.org"


def ratio_quantity(value: float) -> dict | None:
    """Dimensionless quantity (UCUM "1"); None for non-finite values, which FHIR decimals cannot carry."""
    import math

    if value is None or not math.isfinite(value):
        return None
    return {"value": round(float(value), 6), "unit": "ratio", "system": UCUM, "code": "1"}


def _components(pairs: list[tuple[str, float | None]]) -> list[dict]:
    out = []
    for label, value in pairs:
        q = ratio_quantity(value)
        if q is not None:
            out.append({"code": {"text": label}, "valueQuantity": q})
    return out


def observation(key: str, *, kind: str, code_text: str, status: str, subject: dict, ai: bool,
                period: tuple[str, str] | None = None, value: float | None = None, value_string: str | None = None,
                components: list[tuple[str, float | None]] = (), method: str | None = None,
                derived_from: list[dict] = (), device: dict | None = None, study: dict | None = None,
                notes: list[str] = (), performer: dict | None = None,
                confidence_interval: tuple[float | None, float | None] | None = None) -> dict:
    """Research Observation. ``kind`` (category text) separates source-data statistics, AI-derived
    findings and candidate hypotheses; AI-influenced kinds carry AIAST and status preliminary."""
    o = _base("Observation", rid("obs", key), f"{kind}: {code_text}", ai=ai)
    o.update({"status": status, "category": [{"text": kind}], "code": {"text": code_text}, "subject": subject})
    if period:
        o["effectivePeriod"] = {"start": period[0], "end": period[1]}
    if value_string is not None:
        o["valueString"] = value_string
    elif (q := ratio_quantity(value)) is not None:
        o["valueQuantity"] = q
    if comps := _components(list(components)):
        o["component"] = comps
    if method:
        o["method"] = {"text": method}
    if derived_from:
        o["derivedFrom"] = list(derived_from)
    if device:
        o["device"] = device
    if performer:
        o["performer"] = [performer]
    extensions = []
    if confidence_interval and None not in confidence_interval \
            and (lo := ratio_quantity(confidence_interval[0])) and (hi := ratio_quantity(confidence_interval[1])):
        # AI Confidence (IG 1.0.0): "the confidence interval for the result, expressed as a range"
        extensions.append({"url": t.EXT_AI_CONFIDENCE, "valueRange": {"low": lo, "high": hi}})
    if study:
        extensions.append({"url": t.EXT_RESEARCH_STUDY, "valueReference": study})
    if extensions:
        o["extension"] = extensions
    if notes:
        o["note"] = [{"text": n} for n in notes]
    return o


def risk_assessment(key: str, *, subject: dict, occurrence: str, method: str, outcome: str,
                    probability: float, relative_risk: float | None, rationale: str, basis: list[dict],
                    device: dict, study: dict | None = None) -> dict:
    ra = _base("RiskAssessment", rid("risk", key), f"Synthetic group-level prediction: {outcome}", ai=True)
    prediction = {"outcome": {"text": outcome}, "probabilityDecimal": round(float(probability), 6),
                  "rationale": rationale}
    if relative_risk is not None and ratio_quantity(relative_risk):
        prediction["relativeRisk"] = round(float(relative_risk), 6)
    ra.update({"status": "preliminary", "subject": subject, "occurrenceDateTime": occurrence,
               "method": {"text": method}, "performer": device, "basis": list(basis), "prediction": [prediction],
               "note": [{"text": "Unvalidated prediction from a model trained on SYNTHETIC data; not a clinical "
                                 "risk estimate for any real person or population."}]})
    if study:
        ra["extension"] = [{"url": t.EXT_RESEARCH_STUDY, "valueReference": study}]
    return ra
