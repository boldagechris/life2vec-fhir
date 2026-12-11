"""Docker integration tests against the local HAPI FHIR server (`docker compose up -d`).

Server-side enforcement expectations record HAPI 9.0.0's observed behaviour; they are
findings, not requirements we chose.
"""

import json
import subprocess
import time

import pytest

from adapters.fhir import terminology as t
from adapters.fhir.bundle import transaction
from adapters.fhir.server import HapiClient, fetch_bundle, strip_server_meta
from negative_cases import CASES, variant
from provenance.checks import check_bundle
from provenance.graph import key

client = HapiClient()
pytestmark = [pytest.mark.slow, pytest.mark.docker,
              pytest.mark.skipif(not client.is_up(), reason=f"HAPI not reachable at {client.base}")]


@pytest.fixture(scope="module")
def published(built):
    resp = client.transaction(transaction(built.resources))
    assert resp.ok, json.dumps(resp.issues())[:3000]
    return resp


def _normalise(resource):
    r = strip_server_meta(resource)
    # HAPI stores security labels in its own order; label order carries no meaning in FHIR
    if "security" in r.get("meta", {}):
        r["meta"]["security"] = sorted(r["meta"]["security"], key=lambda c: (c["system"], c["code"]))
    if not r.get("meta"):
        r.pop("meta", None)
    return r


def test_server_is_hapi_r4():
    cap = client.capability()
    assert cap["fhirVersion"] == "4.0.1"
    assert cap["software"]["name"] == "HAPI FHIR Server"


@pytest.mark.parametrize("profile", [t.PROFILE_AI_DEVICE, t.PROFILE_AI_MODELCARD, t.PROFILE_AI_PROVENANCE])
def test_ig_profiles_installed(profile):
    found = client.search("StructureDefinition", url=profile)
    assert [sd["version"] for sd in found] == ["1.0.0"]


def test_transaction_persists_every_resource(published, built):
    statuses = [e["response"]["status"] for e in published.body["entry"]]
    assert len(statuses) == len(built.resources)
    assert all(s.startswith(("200", "201")) for s in statuses), statuses


def test_round_trip_preserves_content(published, built):
    for res in built.resources:
        stored = client.read(res["resourceType"], res["id"])
        assert stored.ok, key(res)
        assert _normalise(stored.body) == _normalise(res), key(res)


# Outputs and models have content-derived ids, so a repeated (reproduced) execution adds another
# Provenance for the same target rather than replacing the earlier one.

def test_provenance_search_by_target(published, built):
    found = client.search("Provenance", target=key(built.roles["embeddings_doc"]))
    assert built.roles["prov_inference"]["id"] in {p["id"] for p in found}
    assert all(t.PROFILE_AI_PROVENANCE in p["meta"]["profile"] for p in found)


def test_provenance_search_by_agent(published, built):
    found = {p["id"] for p in client.search("Provenance", agent=key(built.roles["model"]))}
    assert built.roles["prov_inference"]["id"] in found


def test_training_provenance_found_from_model(published, built):
    found = client.search("Provenance", target=key(built.roles["model"]))
    assert built.roles["prov_training"]["id"] in {p["id"] for p in found}
    assert all("profile" not in p["meta"] for p in found)  # training provenance is never AI-Provenance


def test_server_copy_passes_l2(published, built, lineage_env):
    remote = fetch_bundle(client, [key(r) for r in built.resources])
    assert check_bundle(remote, lineage_env["store"])["violations"] == []


def test_republishing_is_idempotent(published, built):
    """An identical PUT creates no new version, which is what makes reproductions harmless (G-26)."""
    def versions():
        return {key(r): client.read(r["resourceType"], r["id"]).body["meta"]["versionId"] for r in built.resources}

    before = versions()
    again = client.transaction(transaction(built.resources))
    assert again.ok
    assert all(e["response"]["status"].startswith("200") for e in again.body["entry"])
    assert versions() == before


def test_storage_persists_across_restart(published, built):
    subprocess.run(["docker", "compose", "restart", "hapi"], check=True, capture_output=True)
    deadline = time.time() + 300
    while time.time() < deadline and not client.is_up():
        time.sleep(5)
    assert client.is_up()
    assert client.read("Device", built.roles["model"]["id"]).ok


# case -> HAPI accepts the write? (observed with HAPI 9.0.0, request validation enabled, 2026-12-11)
HAPI_ACCEPTS = {
    "missing_aiast": False,                   # experimental profile: AIAST slice 1..1 (G-22)
    "missing_aiast_and_profile_claim": True,  # profile not claimed -> nothing requires the label (G-14)
    "missing_model_reference": False,         # AIagent slice is required
    "unresolvable_provenance_target": False,  # referential integrity on write (HAPI-1094)
    "incorrect_profile_url": False,           # HAPI treats an unknown declared profile as an error
    "missing_execution_metadata": True,       # manifest content is opaque to FHIR
    "invalid_resource_type": False,
    "tampered_manifest_checksum": True,       # no SHA-256 integrity element in R4 (G-18)
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_server_side_enforcement(published, bundle, case):
    resp = client.transaction(transaction([e["resource"] for e in variant(bundle, case)["entry"]]))
    assert resp.ok is HAPI_ACCEPTS[case], (resp.status, [i.get("diagnostics", "")[:200] for i in resp.issues()])
    # every case HAPI accepts is still caught by the application rules
    if resp.ok:
        assert check_bundle(variant(bundle, case))["violations"]
    # restore the valid state for the following tests
    assert client.transaction(transaction([e["resource"] for e in bundle["entry"]])).ok


# --- Security-label support (gap G-22/G-23) ---

AIAST_TOKEN = f"{t.CS_OBSERVATION_VALUE}|AIAST"


def _labels(resource):
    return {(s["system"], s["code"]) for s in resource.get("meta", {}).get("security", [])}


def test_security_labels_survive_storage(published, built):
    for res in built.resources:
        stored = client.read(res["resourceType"], res["id"]).body
        assert _labels(stored) == _labels(res), key(res)


def test_security_search_returns_ai_outputs_only(published, built):
    found = client.search("DocumentReference", _security=AIAST_TOKEN)
    ids = {r["id"] for r in found}
    assert built.roles["embeddings_doc"]["id"] in ids
    assert all((t.CS_OBSERVATION_VALUE, "AIAST") in _labels(r) for r in found)
    non_ai = {r["id"] for r in built.resources if r["resourceType"] == "DocumentReference"
              and (t.CS_OBSERVATION_VALUE, "AIAST") not in _labels(r)}
    assert not ids & non_ai


def test_update_cannot_remove_a_security_label(published, built):
    """HAPI keeps labels from earlier versions on update (removal needs $meta-delete)."""
    unlabelled = json.loads(json.dumps(built.roles["embeddings_doc"]))
    unlabelled["meta"]["security"] = [s for s in unlabelled["meta"]["security"] if s["code"] != "AIAST"]
    unlabelled["meta"].pop("profile")  # otherwise the experimental profile rejects the update outright
    unlabelled["description"] += " (label-removal probe)"
    assert client.put(unlabelled).ok
    stored = client.read("DocumentReference", unlabelled["id"]).body
    assert (t.CS_OBSERVATION_VALUE, "AIAST") in _labels(stored)
    assert client.put(built.roles["embeddings_doc"]).ok  # restore content


def _unlabelled_probe(built, keep_profile_claim):
    probe = json.loads(json.dumps(built.roles["embeddings_doc"]))
    probe["id"] = f"l2vf-probe-unlabelled-{'claimed' if keep_profile_claim else 'unclaimed'}"
    probe["meta"]["security"] = [s for s in probe["meta"]["security"] if s["code"] != "AIAST"]
    if not keep_profile_claim:
        probe["meta"].pop("profile")
    return probe


def test_unlabelled_ai_output_claiming_experimental_profile_is_rejected(published, built):
    resp = client.put(_unlabelled_probe(built, keep_profile_claim=True))
    assert resp.status == 422
    assert any("AIAST" in i.get("diagnostics", "") for i in resp.issues())


def test_unlabelled_ai_output_without_profile_claim_is_stored(published, built):
    """The remaining loophole: nothing in the IG makes the label mandatory unless the profile is claimed."""
    probe = _unlabelled_probe(built, keep_profile_claim=False)
    assert client.put(probe).ok
    assert (t.CS_OBSERVATION_VALUE, "AIAST") not in _labels(client.read("DocumentReference", probe["id"]).body)


def test_ig_discovery_query_by_reason_is_not_supported(published, built):
    """G-29: the IG's example `Provenance?target=…&reason=AIAST` uses a search parameter that neither
    R4 core nor the IG defines; HAPI rejects it. agent-role (R4 core) finds the same Provenance."""
    out = key(built.roles["embeddings_doc"])
    resp = client._request("GET", f"Provenance?target={out}&reason={t.CS_OBSERVATION_VALUE}|AIAST")
    assert resp.status == 400 and "reason" in json.dumps(resp.issues())
    found = client.search("Provenance", target=out, **{"agent-role": f"{t.CS_AI_DEVICE_TYPE}|Artificial-Intelligence"})
    assert key(built.roles["prov_inference"]) in {key(p) for p in found}


def test_model_discovery_use_case_3(published, built):
    """IG use case 3: everything a model touched, from the model alone."""
    model = key(built.roles["model"])
    provs = {key(p) for p in client.search("Provenance", agent=model)}
    assert {key(built.roles["prov_inference"]), key(built.roles["prov_analysis"])} <= provs
    obs = {key(o) for o in client.search("Observation", device=model, _count=200)}
    assert {key(o) for o in built.roles["hypotheses"]} <= obs
