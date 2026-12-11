"""Run the pinned Synthea release, offline, in the pinned Java container.

Reproducibility (verified 2026-12-11 on two runs): with fixed ``-s``/``-cs`` seeds and a fixed
end date the patient bundles are byte-identical and the CSV rows identical up to order (Synthea
generates in parallel threads). The end date must be passed with ``-e``: ``-r`` alone leaves the
simulation ending at the wall-clock time (Generator.Options.endTime defaults to
System.currentTimeMillis()), which would change the data every day.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from adapters.fhir.validation import JAVA_IMAGE  # eclipse-temurin 21, pinned by digest

SYNTHEA_VERSION = "4.0.0"
JAR_URL = f"https://github.com/synthetichealth/synthea/releases/download/v{SYNTHEA_VERSION}/synthea-with-dependencies.jar"
# GitHub's recorded digest for the v4.0.0 release asset; re-verified after download
JAR_SHA256 = "ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1"
# Resource types kept in the FHIR bundles (Patient and Encounter are always exported by Synthea).
# Claims, ExplanationOfBenefit and Observation make up ~85% of the volume and are not model inputs.
FHIR_RESOURCES = ["Condition", "MedicationRequest", "Procedure", "Immunization"]


@dataclass(frozen=True)
class SyntheaConfig:
    n_persons: int = 200
    seed: int = 42
    clinician_seed: int = 42
    end_date: str = "2026-01-01"  # simulation reference and end date (UTC)
    years_of_history: int = 12  # FHIR export history; matches the converter's window start
    state: str = "Massachusetts"

    @property
    def dataset_id(self) -> str:
        return f"synthea-{self.state.lower().replace(' ', '-')}-n{self.n_persons}-s{self.seed}"

    def arguments(self) -> list[str]:
        day = self.end_date.replace("-", "")
        return ["-s", str(self.seed), "-cs", str(self.clinician_seed), "-p", str(self.n_persons),
                "-r", day, "-e", day,
                f"--exporter.years_of_history={self.years_of_history}",
                # The CSV exporter drops rows under multi-threading (see convert.py); FHIR is complete
                "--exporter.csv.export=false", "--exporter.fhir.export=true",
                "--exporter.fhir.use_us_core_ig=false",  # base R4: the server has no US Core package
                f"--exporter.fhir.included_resources={','.join(FHIR_RESOURCES)}",
                "--exporter.baseDirectory=/out/", self.state]

    def as_dict(self) -> dict:
        return {**asdict(self), "synthea_version": SYNTHEA_VERSION, "jar_sha256": JAR_SHA256,
                "java_image": JAVA_IMAGE, "arguments": self.arguments()}


def ensure_jar(cache: Path) -> Path:
    jar = cache / f"synthea-with-dependencies-{SYNTHEA_VERSION}.jar"
    if not jar.exists():
        cache.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(JAR_URL, jar)
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != JAR_SHA256:
        raise RuntimeError(f"Synthea jar SHA-256 mismatch: {digest}")
    return jar


def run(cfg: SyntheaConfig, out: Path, cache: Path) -> str:
    """Run Synthea into ``out`` (emptied first); returns its console output."""
    jar = ensure_jar(cache)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    cmd = ["docker", "run", "--rm", "--network", "none",
           "-v", f"{jar.parent.resolve()}:/s:ro", "-v", f"{out.resolve()}:/out", "-w", "/tmp",
           JAVA_IMAGE, "java", "-jar", f"/s/{jar.name}", *cfg.arguments()]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode or not any((out / "fhir").glob("*.json")):
        raise RuntimeError(f"Synthea failed (exit {proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
    return proc.stdout
