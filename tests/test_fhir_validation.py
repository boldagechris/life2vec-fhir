"""L1: the official HL7 validator against the pinned IG (requires Docker; one batched invocation).

The expectations encode what the validator *actually* reports (verified 2026-12-11 with
validator 7.0.7); the comments name the gap where official conformance is weaker than our L2.
"""

import json
import shutil
import subprocess

import pytest

from adapters.fhir.validation import validate
from negative_cases import CASES, variant
from provenance.checks import check_bundle

docker_ok = shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
pytestmark = [pytest.mark.slow, pytest.mark.docker,
              pytest.mark.skipif(not docker_ok, reason="Docker daemon not available")]

# case -> (official errors expected, gate failure expected, caught by L2)
EXPECTED = {
    "valid": (False, False, False),
    "missing_aiast": (True, True, True),                # experimental profile: AIAST slice 1..1 (G-22)
    "missing_aiast_and_profile_claim": (False, True, True),  # profile not claimed -> only the IG's warning (G-14)
    "missing_model_reference": (True, True, True),      # AIagent slice min=1
    "unresolvable_provenance_target": (False, False, True),  # invariant passes vacuously when target unresolved
    "incorrect_profile_url": (False, True, True),       # unknown profile reported as warning only
    "missing_execution_metadata": (False, False, True), # manifest is opaque to FHIR
    "invalid_resource_type": (True, True, True),
    "tampered_manifest_checksum": (False, False, True), # R4 has no SHA-256 integrity element
}


@pytest.fixture(scope="module")
def report(tmp_path_factory, built, lineage_env):
    from adapters.fhir.bundle import collection

    base = json.loads(json.dumps(collection(built.resources, lineage_env["inference_run_id"])))
    d = tmp_path_factory.mktemp("l1")
    files, bundles = [], {"valid": base}
    (d / "valid.json").write_text(json.dumps(base))
    files.append(d / "valid.json")
    for name in CASES:
        bundles[name] = variant(base, name)
        (d / f"{name}.json").write_text(json.dumps(bundles[name]))
        files.append(d / f"{name}.json")
    return validate(files), bundles


def test_validator_actually_executed(report):
    rep, _ = report
    assert rep.executed and rep.raw_output is not None
    assert "7.0.7" in rep.validator and rep.ig == "hl7.fhir.uv.aitransparency#1.0.0"


@pytest.mark.parametrize("case", list(EXPECTED))
def test_layered_detection(report, case):
    rep, bundles = report
    f = f"{case}.json"
    official, gate, l2 = EXPECTED[case]
    assert bool(rep.errors(f)) is official, [i.message for i in rep.errors(f)]
    assert bool(rep.errors(f) or rep.escalated(f)) is gate, [i.message for i in rep.escalated(f)]
    assert bool(check_bundle(bundles[case])["violations"]) is l2
