"""Canonical URLs and codes, copied from the pinned packages (see upstream-pins.json).

Nothing here is invented. Project-local identifier systems live under ``ID_BASE`` and are
explicitly not official or resolvable.
"""

import os

# hl7.fhir.uv.aitransparency#1.0.0
AIT = "http://hl7.org/fhir/uv/aitransparency/StructureDefinition/"
PROFILE_AI_DEVICE = AIT + "AI-Device"
PROFILE_AI_MODELCARD = AIT + "AI-ModelCard"
PROFILE_AI_PROVENANCE = AIT + "AI-Provenance"
EXT_AI_KIND = AIT + "aitransparency.AIKind"
EXT_MODEL_CARD = AIT + "aitransparency.modelCardDescription"
EXT_AI_CONFIDENCE = AIT + "AIconfidence"
IG_PROFILES = {PROFILE_AI_DEVICE, PROFILE_AI_MODELCARD, PROFILE_AI_PROVENANCE, AIT + "AI-InputPrompt"}

CS_AI_DEVICE_TYPE = "http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS"
CS_AI_INPUTS = "http://terminology.hl7.org/CodeSystem/AIinputsCS"

# hl7.terminology.r4#7.5.0
CS_OBSERVATION_VALUE = "http://terminology.hl7.org/CodeSystem/v3-ObservationValue"
CS_ACT_REASON = "http://terminology.hl7.org/CodeSystem/v3-ActReason"
CS_DATA_OPERATION = "http://terminology.hl7.org/CodeSystem/v3-DataOperation"
CS_PARTICIPANT_TYPE = "http://terminology.hl7.org/CodeSystem/provenance-participant-type"

AIAST = {"system": CS_OBSERVATION_VALUE, "code": "AIAST", "display": "Artificial Intelligence asserted"}
HTEST = {"system": CS_ACT_REASON, "code": "HTEST", "display": "test health data"}
HRESCH = {"system": CS_ACT_REASON, "code": "HRESCH", "display": "healthcare research"}
AI_ROLE = {"system": CS_AI_DEVICE_TYPE, "code": "Artificial-Intelligence"}
CREATE = {"system": CS_DATA_OPERATION, "code": "CREATE", "display": "create"}


def participant(code: str) -> dict:
    return {"coding": [{"system": CS_PARTICIPANT_TYPE, "code": code}]}


def ai_kind(code: str) -> dict:
    return {"system": CS_AI_DEVICE_TYPE, "code": code}


# hl7.fhir.uv.extensions.r4#5.4.1
EXT_RESEARCH_STUDY = "http://hl7.org/fhir/StructureDefinition/workflow-researchStudy"
EXT_ALTERNATE_REFERENCE = "http://hl7.org/fhir/StructureDefinition/alternate-reference"

# Project-local namespace (prototype only; confirmed decision AD-9)
ID_BASE = os.environ.get("L2VF_ID_BASE", "http://example.org/life2vec-fhir").rstrip("/")
SYS_RUN_ID = f"{ID_BASE}/identifier/run-id"
SYS_SHA256 = f"{ID_BASE}/identifier/sha256"
SYS_MODEL_VERSION = f"{ID_BASE}/identifier/model-version"
SYS_DATASET_ID = f"{ID_BASE}/identifier/dataset-id"

# Base used for fullUrls; HAPI's address in the Phase 3 compose setup
FHIR_BASE = os.environ.get("L2VF_FHIR_BASE", "http://localhost:8090/fhir").rstrip("/")
