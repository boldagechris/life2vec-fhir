"""L1 validation: the official HL7 FHIR validator, pinned, run in a pinned Java container.

``validate()`` returns a report only after the validator process actually ran; the raw
OperationOutcome output is kept alongside the parsed issues.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATOR_VERSION = "7.0.7"
VALIDATOR_URL = f"https://github.com/hapifhir/org.hl7.fhir.core/releases/download/{VALIDATOR_VERSION}/validator_cli.jar"
VALIDATOR_SHA256 = "f9beb1ebb8f625aee3296200ca7b47aec67385550225a4d8797acd6b8be9c797"
JAVA_IMAGE = "eclipse-temurin@sha256:29a28010cbba870b62ada5c495c258393aef8476c9ba886059de4901024bbd6b"  # 21-jre
IG = "hl7.fhir.uv.aitransparency#1.0.0"
PACKAGES = REPO_ROOT / "infrastructure" / "packages"
FHIR_VERSION = "4.0.1"
CACHE = REPO_ROOT / "fhir" / "validation" / ".cache"
PACKAGE_CACHE = REPO_ROOT / "var" / "fhir-package-cache"
ARGS = [
    "-version", FHIR_VERSION, "-ig", IG,
    # No terminology server: codes are checked against the loaded packages only, nothing is sent to tx.fhir.org
    "-tx", "n/a",
    # Project identifiers use the confirmed example.org namespace (AD-9), which the validator rejects by default
    "-allow-example-urls", "true",
    # EXPERIMENTAL project profiles (AIAST 1..1 Must Support, gap G-22); not an HL7 package
    "-ig", "/pkgs/life2vec-fhir.experimental-0.1.0.tgz",
]


# Validator warnings escalated to failures by project policy (spec §17: fail when relevant profile
# constraints are violated). The IG defines ai-target-aiast with severity "warning", and the validator
# reports an unresolvable meta.profile as a warning; both would otherwise pass silently.
ESCALATED_WARNINGS = (
    "Constraint failed: ai-",  # invariants defined by the AI Transparency IG
    "has not been checked because it could not be found",  # unknown profile URL
)


@dataclass
class Issue:
    file: str
    severity: str
    message: str
    expression: list[str]


@dataclass
class ValidationReport:
    executed: bool
    validator: str
    ig: str
    command: list[str]
    started_at: str
    ended_at: str
    exit_code: int
    issues: list[Issue] = field(default_factory=list)
    raw_output: dict | None = None

    def errors(self, file: str | None = None) -> list[Issue]:
        return [i for i in self.issues if i.severity in ("error", "fatal") and (file is None or i.file == file)]

    def escalated(self, file: str | None = None) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning" and (file is None or i.file == file)
                and any(p in i.message for p in ESCALATED_WARNINGS)]

    @property
    def passed(self) -> bool:
        """Official conformance: no error/fatal issues."""
        return self.executed and not self.errors()

    @property
    def gate_passed(self) -> bool:
        """Project gate: official conformance plus escalated warnings."""
        return self.passed and not self.escalated()

    def to_json(self) -> dict:
        return {**asdict(self), "official_conformance_passed": self.passed, "gate_passed": self.gate_passed,
                "escalation_policy": list(ESCALATED_WARNINGS)}


def ensure_validator() -> Path:
    jar = CACHE / f"validator_cli-{VALIDATOR_VERSION}.jar"
    if not jar.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(VALIDATOR_URL, jar)
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != VALIDATOR_SHA256:
        raise RuntimeError(f"validator jar SHA-256 mismatch: {digest}")
    return jar


def _issues(outcome: dict, file: str) -> list[Issue]:
    return [Issue(file, i["severity"], i.get("details", {}).get("text", i.get("diagnostics", "")),
                  i.get("expression", [])) for i in outcome.get("issue", [])]


def validate(files: list[Path]) -> ValidationReport:
    """Validate JSON resource/bundle files in a single validator invocation."""
    jar = ensure_validator()
    from .experimental_profiles import build

    build()  # deterministic; keeps the package in sync with its source
    PACKAGE_CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        names = []
        for f in files:
            shutil.copy(f, work / f.name)
            names.append(f.name)
        cmd = ["docker", "run", "--rm", "--network", "bridge",
               "-v", f"{jar.parent}:/v:ro", "-v", f"{PACKAGE_CACHE}:/root/.fhir", "-v", f"{work}:/work",
               "-v", f"{PACKAGES}:/pkgs:ro",
               JAVA_IMAGE, "java", "-jar", f"/v/{jar.name}", *[f"/work/{n}" for n in names], *ARGS,
               "-output", "/work/out.json"]
        started = datetime.now(timezone.utc).isoformat()
        proc = subprocess.run(cmd, capture_output=True, text=True)
        ended = datetime.now(timezone.utc).isoformat()
        out = work / "out.json"
        if not out.exists():
            raise RuntimeError(f"validator produced no output (exit {proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
        raw = json.loads(out.read_text())

    issues: list[Issue] = []
    if raw["resourceType"] == "OperationOutcome":
        issues = _issues(raw, names[0])
    else:  # Bundle of OperationOutcomes, one per input file
        for entry in raw.get("entry", []):
            oo = entry["resource"]
            source = next((e["valueString"] for e in oo.get("extension", [])
                           if e["url"].endswith("operationoutcome-file")), "")
            issues += _issues(oo, Path(source).name)
    # Recorded without local paths
    shown = [c.replace(str(REPO_ROOT), "<repo>").replace(str(work), "<tmp>") for c in cmd]
    return ValidationReport(True, f"HL7 FHIR validator {VALIDATOR_VERSION}", IG, shown, started, ended,
                            proc.returncode, issues, raw)
