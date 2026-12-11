"""EXPERIMENTAL project profiles that make the AIAST label mandatory and Must Support (gap G-22).

These are NOT HL7 artifacts. They live in the project's example.org namespace, are marked
draft/experimental, and exist to test whether a profile-level constraint closes the gap that
AI Transparency IG 1.0.0 leaves open (the label is only checked by a warning-level invariant
on AI-Provenance).

  python -m adapters.fhir.experimental_profiles   -> fhir/profiles/ (sources) + package .tgz
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

from . import terminology as t

PACKAGE_NAME = "life2vec-fhir.experimental"
PACKAGE_VERSION = "0.1.0"
REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "fhir" / "profiles"
PACKAGE_FILE = REPO_ROOT / "infrastructure" / "packages" / f"{PACKAGE_NAME}-{PACKAGE_VERSION}.tgz"
AI_OUTPUT_TYPES = ["DocumentReference", "Observation", "RiskAssessment"]
NOTICE = ("EXPERIMENTAL life2vec-fhir research profile. NOT an HL7 artifact and not part of "
          "hl7.fhir.uv.aitransparency. Proposed to close gap G-22 (docs/fhir-gap-analysis.md).")
OBLIGATIONS = ("Must Support obligations (project definition): producers SHALL populate this label on every "
               "resource an AI model produced or influenced; servers SHALL persist it unchanged and support "
               "_security search on it; consumers SHALL display it wherever the resource is shown.")


def profile_url(resource_type: str) -> str:
    return f"{t.ID_BASE}/StructureDefinition/{profile_id(resource_type)}"


def profile_id(resource_type: str) -> str:
    return f"L2VF-AI-Output-{resource_type}"


def structure_definition(rt: str) -> dict:
    sec = f"{rt}.meta.security"
    return {
        "resourceType": "StructureDefinition",
        "id": profile_id(rt),
        "url": profile_url(rt),
        "version": PACKAGE_VERSION,
        "name": f"L2VFAIOutput{rt}",
        "title": f"EXPERIMENTAL AI-generated {rt} (life2vec-fhir)",
        "status": "draft",
        "experimental": True,
        "publisher": "life2vec-fhir contributors (experimental; not HL7)",
        "description": f"{NOTICE} A {rt} produced or influenced by an AI model SHALL carry the "
                       "v3-ObservationValue#AIAST security label.",
        "fhirVersion": "4.0.1",
        "kind": "resource",
        "abstract": False,
        "type": rt,
        "baseDefinition": f"http://hl7.org/fhir/StructureDefinition/{rt}",
        "derivation": "constraint",
        "differential": {"element": [
            {"id": f"{rt}.meta", "path": f"{rt}.meta", "min": 1, "mustSupport": True},
            {"id": sec, "path": sec, "min": 1, "mustSupport": True,
             "slicing": {"discriminator": [{"type": "value", "path": "system"}, {"type": "value", "path": "code"}],
                         "rules": "open"}},
            {"id": f"{sec}:AIAST", "path": sec, "sliceName": "AIAST", "min": 1, "max": "1", "mustSupport": True,
             "short": "Artificial Intelligence asserted (AIAST)",
             "definition": "Security label asserting that this resource was produced or influenced by AI.",
             "comment": OBLIGATIONS},
            {"id": f"{sec}:AIAST.system", "path": f"{sec}.system", "min": 1, "fixedUri": t.CS_OBSERVATION_VALUE},
            {"id": f"{sec}:AIAST.code", "path": f"{sec}.code", "min": 1, "fixedCode": "AIAST"},
        ]},
    }


def package_json() -> dict:
    return {
        "name": PACKAGE_NAME,
        "version": PACKAGE_VERSION,
        "type": "IG",
        "title": "life2vec-fhir experimental profiles",
        "description": NOTICE,
        "canonical": t.ID_BASE,
        "fhirVersions": ["4.0.1"],
        "license": "MIT",
        "author": "life2vec-fhir contributors",
        "dependencies": {"hl7.fhir.r4.core": "4.0.1", "hl7.terminology.r4": "7.5.0"},
    }


def _tar_add(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode, info.uid, info.gid = len(data), 0, 0o644, 0, 0
    tar.addfile(info, io.BytesIO(data))


def build() -> tuple[Path, str]:
    """Write the SD sources and a byte-reproducible package tgz; return its path and SHA-256."""
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    files = {"package/package.json": package_json()}
    index = []
    for rt in AI_OUTPUT_TYPES:
        sd = structure_definition(rt)
        name = f"StructureDefinition-{sd['id']}.json"
        files[f"package/{name}"] = sd
        index.append({"filename": name, "resourceType": "StructureDefinition", "id": sd["id"], "url": sd["url"],
                      "version": sd["version"], "kind": "resource", "type": rt})
        (SOURCE_DIR / name).write_text(json.dumps(sd, indent=2) + "\n")
    files["package/.index.json"] = {"index-version": 1, "files": index}
    (SOURCE_DIR / "package.json").write_text(json.dumps(package_json(), indent=2) + "\n")

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(files):
            _tar_add(tar, name, (json.dumps(files[name], indent=2) + "\n").encode())
    gz = io.BytesIO()
    with gzip.GzipFile(fileobj=gz, mode="wb", mtime=0) as f:
        f.write(raw.getvalue())
    PACKAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    PACKAGE_FILE.write_bytes(gz.getvalue())
    return PACKAGE_FILE, hashlib.sha256(gz.getvalue()).hexdigest()


if __name__ == "__main__":
    path, digest = build()
    print(f"{path.relative_to(REPO_ROOT)} sha256={digest}")
