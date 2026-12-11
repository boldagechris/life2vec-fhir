"""Convert a Synthea run into the ``synthea-clinical/1`` dataset the model pipeline reads.

The event tables are built from Synthea's **FHIR bundles**, not its CSV export: with several
threads the CSV exporter occasionally drops rows (observed 2026-12-11: 8,501 vs 8,521 conditions in
two identically seeded runs, while the FHIR bundles were byte-identical and complete). Building from
FHIR also gives every event the id of the resource it came from (``RESOURCE_ID``), so AI outputs
can cite exactly the input resources the model read.

* Event tables ``USER_ID, RECORD_DATE, <code>, RESOURCE_ID`` for encounters, conditions,
  medications, procedures and immunizations, restricted to [WINDOW_START, end date) and sorted.
* ``person_map.csv`` links USER_ID to the Synthea patient UUID (= FHIR Patient id).
* ``fhir/<uuid>.json`` per patient plus the hospital and practitioner bundles, indexed with
  SHA-256 in ``fhir_bundles.csv`` (a table, so the dataset checksum covers the FHIR inputs).

Observations (vitals, labs, surveys) are not exported or converted: they are numeric measurements,
not events, and would need binning (documented limitation).
"""

from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from data.synthetic.generator import dataset_checksum, sha256_file

from .runner import SyntheaConfig

CONVERTER_VERSION = "1.0.0"
SCHEMA_VERSION = "synthea-clinical/1"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "synthea_clinical_v1.json"
WINDOW_START = "2014-01-01"


# Code systems Synthea uses, tagged in the value: one table can mix systems (conditions: SNOMED CT
# and ICD-10; procedures: SNOMED CT and dental CDT), and the same code may exist in two systems.
SYSTEM_TAGS = {
    "http://snomed.info/sct": "SCT",
    "http://hl7.org/fhir/sid/icd-10": "ICD10",
    "http://www.ada.org/cdt": "CDT",
    "http://www.nlm.nih.gov/research/umls/rxnorm": "RXN",
    "http://hl7.org/fhir/sid/cvx": "CVX",
}


def _first_code(concept: dict) -> str:
    coding = concept["coding"][0]
    if coding["system"] not in SYSTEM_TAGS:
        raise ValueError(f"unexpected code system {coding['system']} (add it to SYSTEM_TAGS)")
    return f"{SYSTEM_TAGS[coding['system']]}_{coding['code']}"


# FHIR resource type -> (table, date getter, code getter)
EVENT_TABLES = {
    "Encounter": ("encounters", lambda r: r["period"]["start"], lambda r: r["class"]["code"]),
    "Condition": ("conditions", lambda r: r["onsetDateTime"], lambda r: _first_code(r["code"])),
    "MedicationRequest": ("medications", lambda r: r["authoredOn"], lambda r: _first_code(r["medicationCodeableConcept"])),
    "Procedure": ("procedures", lambda r: r["performedPeriod"]["start"], lambda r: _first_code(r["code"])),
    "Immunization": ("immunizations", lambda r: r["occurrenceDateTime"], lambda r: _first_code(r["vaccineCode"])),
}

KNOWN_LIMITATIONS = [
    "Synthea simulates US healthcare (demographics, insurers, care patterns); it is not a model of Danish registers.",
    "Only healthcare events are included; there are no labour, education, income or residence events.",
    "Observations (vitals, laboratory results, surveys) are not converted to events.",
    f"Events before {WINDOW_START} are dropped, so earlier onsets of chronic conditions are not visible to the model.",
    "Synthea keeps generating a slot until the patient is alive at the end date; slots where 1,000 attempts all "
    "died are dropped by Synthea, so the living population can be slightly below the requested size.",
    "Disease progression follows Synthea's modules; associations reflect those modules, not real epidemiology.",
]


def _write(path: Path, header: list[str], rows: list[list]) -> int:
    with path.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    return len(rows)


def convert(raw: Path, out: Path, cfg: SyntheaConfig) -> dict:
    """Write the dataset to ``out`` and return its manifest."""
    schema = json.loads(SCHEMA_PATH.read_text())
    if out.exists():
        shutil.rmtree(out)
    (out / "fhir").mkdir(parents=True)
    end = cfg.end_date

    bundles = {}
    for f in sorted((raw / "fhir").glob("*.json")):
        if f.name.startswith(("hospitalInformation", "practitionerInformation")):
            continue
        bundle = json.loads(f.read_text())
        patient = bundle["entry"][0]["resource"]
        if patient["resourceType"] != "Patient":
            raise ValueError(f"{f.name}: first entry is not a Patient")
        bundles[patient["id"]] = (f, bundle)
    user_id = {pid: i for i, pid in enumerate(sorted(bundles), start=1)}
    rows = {"persons": [], "person_map": [], "fhir_bundles": [],
            **{table: [] for table, _, _ in EVENT_TABLES.values()}}
    for pid, (f, bundle) in sorted(bundles.items()):
        uid, patient = user_id[pid], bundle["entry"][0]["resource"]
        rows["persons"].append([uid, patient["birthDate"], {"female": "Female", "male": "Male"}[patient["gender"]]])
        rows["person_map"].append([uid, pid])
        for e in bundle["entry"][1:]:
            r = e["resource"]
            if r["resourceType"] not in EVENT_TABLES:
                continue
            table, date_of, code_of = EVENT_TABLES[r["resourceType"]]
            day = date_of(r)[:10]
            if WINDOW_START <= day < end:
                rows[table].append([uid, day, code_of(r), f"{r['resourceType']}/{r['id']}"])
        shutil.copy(f, out / "fhir" / f"{pid}.json")
        rows["fhir_bundles"].append([uid, pid, f"{pid}.json", sha256_file(out / "fhir" / f"{pid}.json")])
    for shared in ("hospitalInformation", "practitionerInformation"):
        src = next((raw / "fhir").glob(f"{shared}*.json"))  # file name carries a timestamp
        shutil.copy(src, out / "fhir" / f"{shared}.json")
        rows["fhir_bundles"].append([0, "", f"{shared}.json", sha256_file(out / "fhir" / f"{shared}.json")])
    rows = {k: sorted(v) for k, v in rows.items()}

    tables = {}
    for name, spec in schema["tables"].items():
        n = _write(out / f"{name}.csv", spec["columns"], rows[name])
        tables[name] = {"file": f"{name}.csv", "rows": n, "sha256": sha256_file(out / f"{name}.csv")}
    file_hashes = {t["file"]: t["sha256"] for t in tables.values()}
    manifest = {
        "synthetic": True,
        "synthetic_notice": "SYNTHETIC DATA - simulated by Synthea; not observations of real persons.",
        "dataset_id": cfg.dataset_id,
        "version": CONVERTER_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "random_seed": cfg.seed,
        "schema_version": SCHEMA_VERSION,
        "generator": {"name": f"Synthea {cfg.as_dict()['synthea_version']} + life2vec-fhir converter",
                      "version": f"synthea-{cfg.as_dict()['synthea_version']}/converter-{CONVERTER_VERSION}",
                      "description": "Synthea (synthetichealth/synthea, Apache-2.0) run offline with pinned jar, "
                                     "seeds and end date; CSV export converted to event tables (data/synthea/).",
                      "module": __name__, "config": cfg.as_dict()},
        "population_size": len(bundles),
        "observation_window": {"start": WINDOW_START, "end_exclusive": end},
        "variables": schema["variables"],
        "source_categories": schema["source_categories"],
        "tables": tables,
        "checksum": {"algorithm": "sha256", "method": "sha256 of sorted 'file:sha256' lines",
                     "value": dataset_checksum(file_hashes)},
        "known_relationships": [],
        "known_limitations": KNOWN_LIMITATIONS,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
