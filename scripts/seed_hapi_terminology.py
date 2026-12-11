"""Load the CodeSystems HAPI needs for AI Transparency labels from the pinned THO package.

HAPI 9.0.0 does not use CodeSystems from a STORE_ONLY package for request validation, and its
built-in R4 core copy of v3-ObservationValue has no AIAST concept, so AI-labelled resources are
rejected (gap G-19). This copies the CodeSystem unchanged from the SHA-256-verified package
(infrastructure/packages/packages.lock) into the server and waits until AIAST validates.

Usage: python scripts/seed_hapi_terminology.py
"""

import hashlib
import json
import sys
import tarfile
import time
import urllib.parse
from pathlib import Path

from adapters.fhir.server import HapiClient

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "hl7.terminology.r4"
CODE_SYSTEMS = ["package/CodeSystem-v3-ObservationValue.json"]
CHECK = ("http://terminology.hl7.org/CodeSystem/v3-ObservationValue", "6.0.0", "AIAST")


def pinned_package() -> Path:
    for line in (ROOT / "infrastructure/packages/packages.lock").read_text().splitlines():
        if line.startswith(PACKAGE + " "):
            _, version, sha = line.split()
            path = ROOT / f"infrastructure/packages/{PACKAGE}-{version}.tgz"
            if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                sys.exit(f"SHA-256 mismatch for {path}")
            return path
    sys.exit(f"{PACKAGE} not in packages.lock")


def main() -> None:
    client = HapiClient()
    with tarfile.open(pinned_package()) as tgz:
        for member in CODE_SYSTEMS:
            cs = json.load(tgz.extractfile(member))
            resp = client.put(cs)
            if not resp.ok:
                sys.exit(f"PUT CodeSystem/{cs['id']} failed: HTTP {resp.status} {resp.issues()[:1]}")
            print(f"loaded CodeSystem/{cs['id']} {cs['url']}|{cs['version']} (HTTP {resp.status})")
    url, version, code = CHECK
    query = urllib.parse.urlencode({"url": url, "version": version, "code": code})
    for _ in range(60):  # HAPI stores concepts asynchronously
        body = client._request("GET", f"CodeSystem/$validate-code?{query}").body or {}
        if any(p["name"] == "result" and p.get("valueBoolean") for p in body.get("parameter", [])):
            print(f"{url}|{version}#{code} validates")
            return
        time.sleep(5)
    sys.exit(f"{code} still not known to the server after 5 minutes")


if __name__ == "__main__":
    main()
