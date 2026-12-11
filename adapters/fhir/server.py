"""Minimal client for the local HAPI FHIR server (persistence and retrieval only).

The API layer delegates FHIR storage, retrieval and search to HAPI; it does not act as a
FHIR server itself.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .terminology import FHIR_BASE

FHIR_JSON = "application/fhir+json"
# Server-managed fields ignored when comparing a stored resource with what was sent
SERVER_META = {"versionId", "lastUpdated", "source"}


@dataclass
class FhirResponse:
    status: int
    body: dict | None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def issues(self) -> list[dict]:
        if self.body and self.body.get("resourceType") == "OperationOutcome":
            return self.body.get("issue", [])
        return []


class HapiClient:
    def __init__(self, base: str = FHIR_BASE, timeout: float = 120):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> FhirResponse:
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        data = json.dumps(body).encode() if body is not None else None
        # HAPI reuses identical search results for 60 s by default; provenance queries must not be stale
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Accept": FHIR_JSON, "Content-Type": FHIR_JSON,
                                              "Cache-Control": "no-cache"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return FhirResponse(resp.status, json.loads(raw) if raw else None)
        except urllib.error.HTTPError as err:
            raw = err.read()
            try:
                return FhirResponse(err.code, json.loads(raw) if raw else None)
            except json.JSONDecodeError:
                return FhirResponse(err.code, {"text": raw.decode(errors="replace")[:2000]})

    def is_up(self) -> bool:
        try:
            return self._request("GET", "metadata").ok
        except (urllib.error.URLError, OSError):
            return False

    def capability(self) -> dict:
        return self._request("GET", "metadata").body

    def transaction(self, bundle: dict) -> FhirResponse:
        return self._request("POST", "", bundle)

    def put(self, resource: dict) -> FhirResponse:
        return self._request("PUT", f"{resource['resourceType']}/{resource['id']}", resource)

    def read(self, resource_type: str, id_: str) -> FhirResponse:
        return self._request("GET", f"{resource_type}/{id_}")

    def search(self, resource_type: str, **params) -> list[dict]:
        """All matching resources (follows paging)."""
        query = urllib.parse.urlencode(params, doseq=True)
        resp = self._request("GET", f"{resource_type}?{query}" if query else resource_type)
        found = []
        while resp.ok and resp.body:
            found += [e["resource"] for e in resp.body.get("entry", []) if e.get("search", {}).get("mode", "match") == "match"]
            nxt = next((link["url"] for link in resp.body.get("link", []) if link["relation"] == "next"), None)
            if not nxt:
                break
            resp = self._request("GET", nxt)
        return found

    def validate(self, resource: dict, profile: str | None = None) -> FhirResponse:
        path = f"{resource['resourceType']}/$validate"
        if profile:
            path += "?" + urllib.parse.urlencode({"profile": profile})
        return self._request("POST", path, resource)


def strip_server_meta(resource: dict) -> dict:
    r = json.loads(json.dumps(resource))
    meta = r.get("meta", {})
    for k in SERVER_META:
        meta.pop(k, None)
    return r


def fetch_bundle(client: HapiClient, refs: list[str]) -> dict:
    """Read the given ``Type/id`` references back from the server into a collection bundle."""
    entries = []
    for ref in refs:
        resp = client.read(*ref.split("/", 1))
        if not resp.ok:
            raise LookupError(f"{ref}: HTTP {resp.status}")
        entries.append({"fullUrl": f"{client.base}/{ref}", "resource": resp.body})
    return {"resourceType": "Bundle", "type": "collection", "entry": entries}
