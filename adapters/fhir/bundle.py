"""Collection bundles (export, validation) and transaction bundles (persistence to HAPI)."""

from __future__ import annotations

from datetime import datetime, timezone

from .resources import rid
from .terminology import FHIR_BASE


def full_url(resource: dict) -> str:
    return f"{FHIR_BASE}/{resource['resourceType']}/{resource['id']}"


def collection(resources: list[dict], key: str) -> dict:
    """References are relative (``Type/id``) and resolve against the entries' fullUrls."""
    return {
        "resourceType": "Bundle",
        "id": rid("bundle", key),
        "meta": {"security": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ActReason", "code": "HTEST",
                               "display": "test health data"}]},
        "type": "collection",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "entry": [{"fullUrl": full_url(res), "resource": res} for res in resources],
    }


def transaction(resources: list[dict]) -> dict:
    """Client-assigned ids via PUT, so repeated exports update rather than duplicate."""
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [{"fullUrl": full_url(res), "resource": res,
                   "request": {"method": "PUT", "url": f"{res['resourceType']}/{res['id']}"}} for res in resources],
    }
