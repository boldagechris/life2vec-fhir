"""Person-level variables computed directly from the synthetic source tables (independent of the model).

Exposures use events before the corpus threshold (the model's input window); outcomes use
events in the follow-up window from the threshold to the end of observation.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

EXPOSURES = {
    "age_50_plus": "Aged 50 or older at the threshold date",
    "female": "Sex recorded as Female",
    "basic_education": "Highest education EDU_BASIC before the threshold",
    "higher_education": "Highest education EDU_BACHELOR or EDU_MASTER before the threshold",
    "ever_unemployed": "Any unemployment spell starting before the threshold",
    "recent_unemployment_onset": "Unemployment spell starting in the 12 months before the threshold",
    "chronic_d03_before": "Synthetic chronic diagnosis SYN_D03 before the threshold",
    "inpatient_before": "Any INPATIENT encounter before the threshold",
    "low_income": "Mean income band before the threshold at or below the population's lower quartile",
    "moved_region": "Any residential region change before the threshold",
    "region_r01": "Last region before the threshold is R01 (negative-control variable, N1)",
}
OUTCOMES = {
    "d07_followup": "Synthetic diagnosis SYN_D07 during follow-up",
    "d03_followup": "Synthetic chronic diagnosis SYN_D03 during follow-up",
    "inpatient_followup": "Any INPATIENT encounter during follow-up",
}


def person_table(dataset_dir: Path, threshold: str) -> pd.DataFrame:
    T = pd.Timestamp(threshold)
    read = lambda name: pd.read_csv(dataset_dir / f"{name}.csv", dtype=str, keep_default_na=False
                                    ).assign(USER_ID=lambda x: x.USER_ID.astype(int),
                                             RECORD_DATE=lambda x: pd.to_datetime(x.RECORD_DATE, format="%Y-%m-%d"))
    persons = pd.read_csv(dataset_dir / "persons.csv", parse_dates=["BIRTHDAY"]).set_index("USER_ID")
    health, labour, edu, income, residence = (read(n) for n in ("health", "labour", "education", "income", "residence"))
    pre = lambda df: df[df.RECORD_DATE < T]
    post = lambda df: df[df.RECORD_DATE >= T]
    ids = persons.index

    def flag(df) -> pd.Series:
        return pd.Series(ids.isin(set(df.USER_ID)), index=ids)

    edu_last = pre(edu).sort_values("RECORD_DATE").groupby("USER_ID").EDU_LEVEL.last().reindex(ids)
    inc = pre(income).assign(b=lambda x: x.INCOME_BAND.str[1:].astype(int)).groupby("USER_ID").b.mean().reindex(ids)
    region_last = pre(residence).sort_values("RECORD_DATE").groupby("USER_ID").REGION.last().reindex(ids)
    moves = pre(residence).groupby("USER_ID").size().reindex(ids, fill_value=0)
    unemp = pre(labour)[lambda x: x.LABOUR_STATUS == "UNEMPLOYED"]
    h_pre, h_post = pre(health), post(health)

    t = pd.DataFrame(index=ids)
    t["age_at_threshold"] = T.year - persons.BIRTHDAY.dt.year
    t["sex"] = persons.SEX
    t["age_50_plus"] = t.age_at_threshold >= 50
    t["female"] = persons.SEX == "Female"
    t["basic_education"] = edu_last == "EDU_BASIC"
    t["higher_education"] = edu_last.isin(["EDU_BACHELOR", "EDU_MASTER"])
    t["ever_unemployed"] = flag(unemp)
    t["recent_unemployment_onset"] = flag(unemp[unemp.RECORD_DATE >= T - pd.Timedelta(days=365)])
    t["chronic_d03_before"] = flag(h_pre[h_pre.DIAGNOSIS == "SYN_D03"])
    t["inpatient_before"] = flag(h_pre[h_pre.ENCOUNTER_TYPE == "INPATIENT"])
    t["low_income"] = inc <= inc.quantile(0.25)
    t["moved_region"] = moves > 1  # first record is the baseline region
    t["region_r01"] = region_last == "R01"
    t["d07_followup"] = flag(h_post[h_post.DIAGNOSIS == "SYN_D07"])
    t["d03_followup"] = flag(h_post[h_post.DIAGNOSIS == "SYN_D03"])
    t["inpatient_followup"] = flag(h_post[h_post.ENCOUNTER_TYPE == "INPATIENT"])
    t["stratum"] = pd.cut(t.age_at_threshold, [0, 39, 54, 200], labels=["<40", "40-54", "55+"]).astype(str) + "/" + t.sex
    return t


def bag_of_counts(dataset_dir: Path, threshold: str, ids: np.ndarray) -> np.ndarray:
    """Baseline representation: counts of every categorical value before the threshold, plus age and sex."""
    T = pd.Timestamp(threshold)
    cols = {"health": ["ENCOUNTER_TYPE", "DIAGNOSIS"], "labour": ["LABOUR_STATUS", "INDUSTRY"],
            "education": ["EDU_LEVEL"], "income": ["INCOME_BAND"], "residence": ["REGION"]}
    parts = []
    for name, fields in cols.items():
        df = pd.read_csv(dataset_dir / f"{name}.csv", parse_dates=["RECORD_DATE"], dtype={f: str for f in fields})
        df = df[df.RECORD_DATE < T]
        for f in fields:
            parts.append(pd.crosstab(df.USER_ID, f + "=" + df[f].fillna("")).reindex(ids, fill_value=0))
    persons = pd.read_csv(dataset_dir / "persons.csv", parse_dates=["BIRTHDAY"]).set_index("USER_ID").reindex(ids)
    demo = pd.DataFrame({"age": T.year - persons.BIRTHDAY.dt.year, "female": (persons.SEX == "Female").astype(int)},
                        index=ids)
    return pd.concat([*parts, demo], axis=1).fillna(0).to_numpy(dtype=float)
