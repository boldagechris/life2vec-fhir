"""Deterministic synthetic longitudinal registry generator.

Every value produced here is SYNTHETIC. Codes such as ``SYN_D07`` or ``R03`` are
placeholders; they are not ICD-10, NACE, DISCED or Danish municipality codes.

The population is simulated month by month over ``[start, end)``. A small number of
relationships are planted deliberately (see ``KNOWN_RELATIONSHIPS``) so that downstream
analyses can be checked against a known ground truth.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

GENERATOR_VERSION = "1.0.0"
SCHEMA_VERSION = "synthetic-registry/1"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "synthetic_registry_v1.json"

EDU_LEVELS = ["EDU_BASIC", "EDU_UPPER_SECONDARY", "EDU_VOCATIONAL", "EDU_BACHELOR", "EDU_MASTER"]
REGIONS = [f"R{i:02d}" for i in range(1, 6)]
INDUSTRIES = [f"IND_{i:02d}" for i in range(1, 11)]
ENCOUNTER_TYPES = ["GP", "OUTPATIENT", "INPATIENT", "EMERGENCY"]
# SYN_D03 and SYN_D07 carry planted relationships; the rest are background noise.
BACKGROUND_DIAGNOSES = [f"SYN_D{i:02d}" for i in range(1, 11) if i not in (3, 7)]


@dataclass(frozen=True)
class GeneratorConfig:
    n_persons: int = 1000
    seed: int = 42
    start: str = "2020-01-01"
    end: str = "2028-01-01"  # exclusive
    dataset_name: str = "synthetic-registry"
    # Planted-relationship parameters (recorded in the manifest)
    unemployment_d07_rate_ratio: float = 3.0
    unemployment_d07_window_months: int = 12
    d07_base_monthly_hazard: float = 0.002
    chronic_inpatient_rate_ratio: float = 2.0
    income_bands_per_education_level: float = 1.0
    low_education_job_loss_ratio: float = 1.5

    @property
    def dataset_id(self) -> str:
        return f"{self.dataset_name}-n{self.n_persons}-s{self.seed}"


KNOWN_RELATIONSHIPS = [
    {
        "id": "R1",
        "description": "Onset of an unemployment spell multiplies the monthly hazard of synthetic "
        "diagnosis SYN_D07 by `unemployment_d07_rate_ratio` for `unemployment_d07_window_months` months.",
        "variables": ["LABOUR_STATUS", "DIAGNOSIS"],
        "type": "planted, causal within the simulation",
        "parameters": ["unemployment_d07_rate_ratio", "unemployment_d07_window_months", "d07_base_monthly_hazard"],
    },
    {
        "id": "R2",
        "description": "Each education level above EDU_BASIC shifts the expected income band up by "
        "`income_bands_per_education_level`; months of unemployment shift it down.",
        "variables": ["EDU_LEVEL", "INCOME_BAND", "LABOUR_STATUS"],
        "type": "planted, causal within the simulation",
        "parameters": ["income_bands_per_education_level"],
    },
    {
        "id": "R3",
        "description": "Healthcare encounter rate and onset hazard of chronic synthetic diagnosis SYN_D03 increase with age.",
        "variables": ["BIRTHDAY", "ENCOUNTER_TYPE", "DIAGNOSIS"],
        "type": "planted, causal within the simulation",
        "parameters": [],
    },
    {
        "id": "R4",
        "description": "After SYN_D03 onset, the monthly INPATIENT encounter probability is multiplied by "
        "`chronic_inpatient_rate_ratio`.",
        "variables": ["DIAGNOSIS", "ENCOUNTER_TYPE"],
        "type": "planted, causal within the simulation",
        "parameters": ["chronic_inpatient_rate_ratio"],
    },
    {
        "id": "R5",
        "description": "Persons with EDU_BASIC lose employment `low_education_job_loss_ratio` times as often.",
        "variables": ["EDU_LEVEL", "LABOUR_STATUS"],
        "type": "planted, causal within the simulation",
        "parameters": ["low_education_job_loss_ratio"],
    },
    {
        "id": "N1",
        "description": "NEGATIVE CONTROL: REGION has no effect on any labour, income or health variable.",
        "variables": ["REGION"],
        "type": "planted null relationship",
        "parameters": [],
    },
]

KNOWN_LIMITATIONS = [
    "All data are synthetic; no real persons, CPR numbers or registry records are represented.",
    "Codes are placeholders and carry no clinical, occupational or geographic meaning.",
    "The simulation uses a monthly time step; event dates are drawn uniformly within the month.",
    "Relationships are deliberately simple and few; real registry data has far richer dependence, "
    "measurement error, coding changes and missingness that are not simulated.",
    "Marginal distributions (age, education, unemployment rates) are stylised and not calibrated to "
    "Danish population statistics.",
    "Deaths, emigration and immigration are not simulated; every person is observed for the whole window.",
]


def _month_starts(start: date, end: date) -> list[date]:
    months, y, m = [], start.year, start.month
    while date(y, m, 1) < end:
        months.append(date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def _day_in_month(rng: np.random.Generator, month: date) -> str:
    return month.replace(day=int(rng.integers(1, 29))).isoformat()


def simulate(cfg: GeneratorConfig) -> dict[str, list[dict]]:
    """Return the event tables as lists of rows. Pure function of ``cfg``."""
    rng = np.random.default_rng(cfg.seed)
    start, end = date.fromisoformat(cfg.start), date.fromisoformat(cfg.end)
    months = _month_starts(start, end)

    tables: dict[str, list[dict]] = {k: [] for k in ("persons", "residence", "education", "labour", "income", "health")}

    for pid in range(1, cfg.n_persons + 1):
        birth_year = int(rng.integers(1955, 2001))
        birthday = date(birth_year, int(rng.integers(1, 13)), int(rng.integers(1, 29)))
        sex = "Female" if rng.random() < 0.5 else "Male"
        tables["persons"].append({"USER_ID": pid, "BIRTHDAY": birthday.isoformat(), "SEX": sex})

        # Baseline state, recorded as events on the first day of the window
        edu = int(rng.choice(5, p=[0.2, 0.3, 0.2, 0.18, 0.12]))
        region = str(rng.choice(REGIONS))
        age0 = start.year - birth_year
        p_out = 0.35 if age0 >= 60 else 0.08
        status = "OUT_OF_LABOUR_FORCE" if rng.random() < p_out else ("UNEMPLOYED" if rng.random() < 0.07 else "EMPLOYED")
        industry = str(rng.choice(INDUSTRIES))
        base_income = float(rng.normal(3.0, 1.0))
        chronic = False
        last_unemployment_onset: int | None = None
        months_unemployed_this_year = 0

        d0 = start.isoformat()
        tables["residence"].append({"USER_ID": pid, "RECORD_DATE": d0, "REGION": region})
        tables["education"].append({"USER_ID": pid, "RECORD_DATE": d0, "EDU_LEVEL": EDU_LEVELS[edu]})
        tables["labour"].append({"USER_ID": pid, "RECORD_DATE": d0, "LABOUR_STATUS": status,
                                 "INDUSTRY": industry if status == "EMPLOYED" else ""})

        for t, month in enumerate(months):
            age = month.year - birth_year

            # Residence (N1: region affects nothing downstream)
            if rng.random() < (0.012 if age < 35 else 0.004):
                region = str(rng.choice([r for r in REGIONS if r != region]))
                tables["residence"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month), "REGION": region})

            # Education attainment among the young
            if age < 35 and edu < 4 and rng.random() < 0.006:
                edu += 1
                tables["education"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month), "EDU_LEVEL": EDU_LEVELS[edu]})

            # Labour market transitions (R5)
            new_status = status
            if status == "EMPLOYED":
                p_loss = 0.008 * (cfg.low_education_job_loss_ratio if edu == 0 else 1.0)
                if rng.random() < p_loss:
                    new_status = "UNEMPLOYED"
                elif age >= 63 and rng.random() < 0.02:
                    new_status = "OUT_OF_LABOUR_FORCE"
            elif status == "UNEMPLOYED":
                if rng.random() < 0.12:
                    new_status = "EMPLOYED"
                    industry = str(rng.choice(INDUSTRIES))
            if new_status != status:
                status = new_status
                if status == "UNEMPLOYED":
                    last_unemployment_onset = t
                tables["labour"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month), "LABOUR_STATUS": status,
                                         "INDUSTRY": industry if status == "EMPLOYED" else ""})
            months_unemployed_this_year += status == "UNEMPLOYED"

            # Healthcare (R1, R3, R4)
            if not chronic and rng.random() < 0.0004 * max(age - 20, 0) / 10:
                chronic = True
                tables["health"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month),
                                         "ENCOUNTER_TYPE": "OUTPATIENT", "DIAGNOSIS": "SYN_D03"})
            d07_hazard = cfg.d07_base_monthly_hazard
            if last_unemployment_onset is not None and t - last_unemployment_onset < cfg.unemployment_d07_window_months:
                d07_hazard *= cfg.unemployment_d07_rate_ratio
            if rng.random() < d07_hazard:
                tables["health"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month),
                                         "ENCOUNTER_TYPE": "GP", "DIAGNOSIS": "SYN_D07"})
            if rng.random() < 0.04 + 0.0015 * max(age - 20, 0):
                enc = str(rng.choice(["GP", "OUTPATIENT", "EMERGENCY"], p=[0.7, 0.2, 0.1]))
                diag = str(rng.choice(BACKGROUND_DIAGNOSES)) if rng.random() < 0.5 else ""
                tables["health"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month),
                                         "ENCOUNTER_TYPE": enc, "DIAGNOSIS": diag})
            if rng.random() < 0.003 * (cfg.chronic_inpatient_rate_ratio if chronic else 1.0):
                tables["health"].append({"USER_ID": pid, "RECORD_DATE": _day_in_month(rng, month),
                                         "ENCOUNTER_TYPE": "INPATIENT", "DIAGNOSIS": "SYN_D03" if chronic else ""})

            # Yearly income band, recorded at year end (R2)
            if month.month == 12:
                expected = base_income + cfg.income_bands_per_education_level * edu - months_unemployed_this_year / 4
                band = int(np.clip(round(expected + rng.normal(0, 0.7)), 1, 10))
                tables["income"].append({"USER_ID": pid, "RECORD_DATE": month.replace(day=31).isoformat(),
                                         "INCOME_BAND": f"B{band:02d}"})
                months_unemployed_this_year = 0

    for name, rows in tables.items():
        if name != "persons":
            rows.sort(key=lambda r: (r["USER_ID"], r["RECORD_DATE"]))
    return tables


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dataset_checksum(files: dict[str, str]) -> str:
    """SHA-256 over the canonical, sorted ``name:sha256`` listing of the data files."""
    listing = "\n".join(f"{name}:{digest}" for name, digest in sorted(files.items()))
    return hashlib.sha256(listing.encode()).hexdigest()


def generate(cfg: GeneratorConfig, out_root: Path) -> Path:
    """Write the dataset and its manifest to ``out_root/<dataset_id>`` and return that directory."""
    schema = json.loads(SCHEMA_PATH.read_text())
    out = out_root / cfg.dataset_id
    out.mkdir(parents=True, exist_ok=True)
    tables = simulate(cfg)

    file_hashes = {}
    for name, rows in tables.items():
        path = out / f"{name}.csv"
        columns = list(schema["tables"][name]["columns"])
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        file_hashes[path.name] = sha256_file(path)

    manifest = {
        "synthetic": True,
        "synthetic_notice": "SYNTHETIC DATA - generated by a simulation; not observations of real persons.",
        "dataset_id": cfg.dataset_id,
        "version": GENERATOR_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "random_seed": cfg.seed,
        "schema_version": SCHEMA_VERSION,
        "generator": {"module": __name__, "version": GENERATOR_VERSION, "config": asdict(cfg)},
        "population_size": cfg.n_persons,
        "observation_window": {"start": cfg.start, "end_exclusive": cfg.end},
        "variables": schema["variables"],
        "source_categories": schema["source_categories"],
        "tables": {name: {"file": f"{name}.csv", "rows": len(rows), "sha256": file_hashes[f"{name}.csv"]}
                   for name, rows in tables.items()},
        "checksum": {"algorithm": "sha256", "method": "sha256 of sorted 'file:sha256' lines", "value": dataset_checksum(file_hashes)},
        "known_relationships": KNOWN_RELATIONSHIPS,
        "known_limitations": KNOWN_LIMITATIONS,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return out


def verify(dataset_dir: Path) -> dict:
    """Recompute file hashes; raise ``ValueError`` if any file differs from the manifest."""
    manifest = json.loads((dataset_dir / "manifest.json").read_text())
    actual = {t["file"]: sha256_file(dataset_dir / t["file"]) for t in manifest["tables"].values()}
    mismatched = [t["file"] for t in manifest["tables"].values() if actual[t["file"]] != t["sha256"]]
    if mismatched or dataset_checksum(actual) != manifest["checksum"]["value"]:
        raise ValueError(f"dataset {manifest['dataset_id']} fails checksum verification: {mismatched or 'listing'}")
    return manifest
