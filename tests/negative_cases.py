"""Mutations of a valid transparency bundle, one per spec §17 negative case."""

import base64
import copy
import json

from adapters.fhir import terminology as t


def _find(bundle, pred):
    return next(e["resource"] for e in bundle["entry"] if pred(e["resource"]))


def _type_text(text):
    return lambda r: r["resourceType"] == "DocumentReference" and r.get("type", {}).get("text") == text


def _ai_prov(r):
    return r["resourceType"] == "Provenance" and t.PROFILE_AI_PROVENANCE in r.get("meta", {}).get("profile", [])


def missing_aiast(b):
    emb = _find(b, _type_text("Person embeddings (model output)"))
    emb["meta"]["security"] = [s for s in emb["meta"]["security"] if s["code"] != "AIAST"]


def missing_model_reference(b):
    prov = _find(b, _ai_prov)
    prov["agent"] = [a for a in prov["agent"] if "role" not in a]


def missing_aiast_and_profile_claim(b):
    """Loophole: a profile only binds when claimed; drop both the label and the claim."""
    emb = _find(b, _type_text("Person embeddings (model output)"))
    emb["meta"]["security"] = [s for s in emb["meta"]["security"] if s["code"] != "AIAST"]
    emb["meta"].pop("profile", None)


def unresolvable_provenance_target(b):
    _find(b, _ai_prov)["target"] = [{"reference": "DocumentReference/l2vf-does-not-exist"}]


def incorrect_profile_url(b):
    dev = _find(b, lambda r: t.PROFILE_AI_DEVICE in r.get("meta", {}).get("profile", []))
    dev["meta"]["profile"] = ["http://hl7.org/fhir/uv/aitransparency/StructureDefinition/AI-Devices"]


def missing_execution_metadata(b):
    doc = _find(b, _type_text("AI execution manifest (inference)"))
    att = doc["content"][0]["attachment"]
    payload = json.loads(base64.b64decode(att["data"]))
    del payload["model"]
    del payload["output_checksums"]
    data = json.dumps(payload).encode()
    att["data"], att["size"] = base64.b64encode(data).decode(), len(data)
    import hashlib  # keep the hash consistent so only completeness fails

    for ident in doc["identifier"]:
        if ident["system"] == t.SYS_SHA256:
            ident["value"] = hashlib.sha256(data).hexdigest()


def invalid_resource_type(b):
    _find(b, lambda r: r["resourceType"] == "Group")["resourceType"] = "SyntheticCohort"


def tampered_manifest_checksum(b):
    doc = _find(b, _type_text("AI execution manifest (training)"))
    att = doc["content"][0]["attachment"]
    payload = json.loads(base64.b64decode(att["data"]))
    payload["random_seed"] = 999
    data = json.dumps(payload).encode()
    att["data"], att["size"] = base64.b64encode(data).decode(), len(data)


CASES = {
    "missing_aiast": missing_aiast,
    "missing_aiast_and_profile_claim": missing_aiast_and_profile_claim,
    "missing_model_reference": missing_model_reference,
    "unresolvable_provenance_target": unresolvable_provenance_target,
    "incorrect_profile_url": incorrect_profile_url,
    "missing_execution_metadata": missing_execution_metadata,
    "invalid_resource_type": invalid_resource_type,
    "tampered_manifest_checksum": tampered_manifest_checksum,
}


def variant(bundle, name):
    b = copy.deepcopy(bundle)
    CASES[name](b)
    return b
