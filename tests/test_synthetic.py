import csv
import json

import pytest

from data.synthetic.generator import KNOWN_RELATIONSHIPS, GeneratorConfig, generate, simulate, verify

REQUIRED_MANIFEST_FIELDS = [
    "dataset_id", "version", "generated_at", "random_seed", "schema_version", "variables",
    "source_categories", "checksum", "known_relationships", "known_limitations", "synthetic",
]


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    return generate(GeneratorConfig(n_persons=150, seed=7), tmp_path_factory.mktemp("ds"))


def test_same_seed_reproduces_identical_checksum(tmp_path, small):
    again = generate(GeneratorConfig(n_persons=150, seed=7), tmp_path)
    a = json.loads((small / "manifest.json").read_text())
    b = json.loads((again / "manifest.json").read_text())
    assert a["checksum"] == b["checksum"]
    assert a["tables"] == b["tables"]


def test_different_seed_changes_checksum(tmp_path, small):
    other = generate(GeneratorConfig(n_persons=150, seed=8), tmp_path)
    a = json.loads((small / "manifest.json").read_text())
    b = json.loads((other / "manifest.json").read_text())
    assert a["checksum"]["value"] != b["checksum"]["value"]


def test_population_size_is_configurable(small):
    with open(small / "persons.csv") as f:
        assert sum(1 for _ in csv.DictReader(f)) == 150


def test_manifest_has_required_fields_and_is_labelled_synthetic(small):
    manifest = json.loads((small / "manifest.json").read_text())
    for key in REQUIRED_MANIFEST_FIELDS:
        assert key in manifest, key
    assert manifest["synthetic"] is True
    assert manifest["checksum"]["algorithm"] == "sha256"
    assert {r["id"] for r in manifest["known_relationships"]} == {r["id"] for r in KNOWN_RELATIONSHIPS}
    domains = {c["domain"] for c in manifest["source_categories"].values()}
    assert domains == {"healthcare", "non-healthcare"}


def test_verify_detects_modified_dataset(tmp_path):
    ds = generate(GeneratorConfig(n_persons=20, seed=1), tmp_path)
    verify(ds)
    with open(ds / "health.csv", "a") as f:
        f.write("1,2021-01-01,GP,SYN_D07\n")
    with pytest.raises(ValueError, match="checksum"):
        verify(ds)


def test_events_lie_within_observation_window():
    cfg = GeneratorConfig(n_persons=50, seed=3)
    tables = simulate(cfg)
    for name, rows in tables.items():
        if name == "persons":
            continue
        assert all(cfg.start <= r["RECORD_DATE"] < cfg.end for r in rows), name


def test_planted_unemployment_relationship_is_present():
    """R1 is visible in the raw data: SYN_D07 is more frequent among persons with an unemployment spell."""
    tables = simulate(GeneratorConfig(n_persons=3000, seed=11))
    unemployed = {r["USER_ID"] for r in tables["labour"] if r["LABOUR_STATUS"] == "UNEMPLOYED"}
    d07 = {r["USER_ID"] for r in tables["health"] if r["DIAGNOSIS"] == "SYN_D07"}
    everyone = {r["USER_ID"] for r in tables["persons"]}
    rate_u = len(d07 & unemployed) / len(unemployed)
    rate_n = len(d07 - unemployed) / len(everyone - unemployed)
    assert rate_u > 1.3 * rate_n
