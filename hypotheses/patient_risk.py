"""Patient-level risk analysis for the ``synthea-clinical/1`` dataset (Phase 7).

For each patient: a cross-validated (out-of-fold) predicted probability of an emergency or
inpatient encounter in follow-up, from the foundation model's person embedding, together with the
FHIR resources the model read for that patient (events before the threshold). Discrimination is
reported against age/sex and bag-of-counts baselines, with bootstrap CIs.

An out-of-fold prediction is never made by a model that saw that patient's outcome. The outputs are
EXPLORATORY research outputs about SYNTHETIC patients, not clinical risk estimates.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel

from data.synthetic.generator import sha256_file
from provenance.environment import REPO_ROOT, code_version, dependencies, execution_environment, portable_path
from provenance.manifest import ExecutionManifest, ManifestStore

from .engine import _finite, _probe

ANALYSIS_VERSION = "1.0.0"
EVENT_TABLES = ["encounters", "conditions", "medications", "procedures", "immunizations"]
OUTCOME = {"name": "acute_care_followup", "encounter_classes": ["EMER", "IMP"],
           "definition": "At least one emergency (EMER) or inpatient (IMP) encounter from the threshold to the end "
                         "of observation"}
LIMITATIONS = [
    "SYNTHETIC patients simulated by Synthea; the predictions say nothing about real persons.",
    "Out-of-fold predictions from a model fitted on the same small cohort; probabilities are not calibrated.",
    "The outcome is defined from Synthea encounter classes, which follow Synthea's care-seeking modules.",
    "Exploratory: no external validation, no causal interpretation.",
]


class RiskConfig(BaseModel):
    seed: int = 0
    pooling: str = "mean"
    n_boot: int = 1000
    cv_folds: int = 5


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run(store: ManifestStore, inference_run_id: str, cfg: RiskConfig = RiskConfig(),
        out_root: Path = Path("var/analyses")) -> tuple[Path, ExecutionManifest]:
    started, run_id = _now(), str(uuid.uuid4())
    inference = store.read(inference_run_id)
    preprocessing = store.read(inference.inputs["preprocessing_run_id"])
    generation = next(m for m in reversed(store.find(kind="data-generation"))
                      if m.dataset.checksum_sha256 == inference.dataset.checksum_sha256)
    dataset_dir = Path(generation.outputs["dataset_dir"])
    dataset_dir = dataset_dir if dataset_dir.is_absolute() else REPO_ROOT / dataset_dir
    emb_path = Path(inference.outputs["output_dir"])
    emb_path = (emb_path if emb_path.is_absolute() else REPO_ROOT / emb_path) / inference.outputs["embeddings"]["file"]
    if sha256_file(emb_path) != inference.output_checksums["embeddings.npz"]:
        raise ValueError("embeddings file does not match its inference manifest checksum")

    threshold = preprocessing.parameters["temporal_separation"]["model_input_before"]
    emb = np.load(emb_path)
    ids = emb["person_id"].astype(int)
    E = emb[cfg.pooling]

    persons = pd.read_csv(dataset_dir / "persons.csv", dtype={"BIRTHDAY": str}).set_index("USER_ID").loc[ids]
    synthea_id = pd.read_csv(dataset_dir / "person_map.csv").set_index("USER_ID").SYNTHEA_ID.loc[ids]
    events = pd.concat([pd.read_csv(dataset_dir / f"{t}.csv", dtype=str).set_axis(
        ["USER_ID", "RECORD_DATE", "CODE", "RESOURCE_ID"], axis=1).assign(TABLE=t) for t in EVENT_TABLES])
    events["USER_ID"] = events.USER_ID.astype(int)
    before, after = events[events.RECORD_DATE < threshold], events[events.RECORD_DATE >= threshold]

    acute = after[(after.TABLE == "encounters") & after.CODE.isin(OUTCOME["encounter_classes"])]
    y = np.isin(ids, acute.USER_ID.unique()).astype(int)
    age = (pd.Timestamp(threshold) - pd.to_datetime(persons.BIRTHDAY, format="%Y-%m-%d")).dt.days / 365.25
    demo = np.column_stack([age.to_numpy(), (persons.SEX == "Female").astype(int).to_numpy()])
    counts = before.assign(TOKEN=before.TABLE + ":" + before.CODE).pivot_table(
        index="USER_ID", columns="TOKEN", aggfunc="size", fill_value=0).reindex(ids, fill_value=0).to_numpy()

    probes = {name: _probe(X, y, cfg) for name, X in
              (("embedding", E), ("bag_of_counts", counts), ("age_sex", demo))}
    if "scores" not in probes["embedding"]:
        raise ValueError(f"cannot produce patient-level predictions: {int(y.sum())} positive cases are too few "
                         f"for {cfg.cv_folds}-fold cross-validation")
    scores = probes["embedding"].pop("scores")
    for p in probes.values():
        p.pop("scores", None)

    inputs = before.groupby("USER_ID").RESOURCE_ID.apply(sorted).to_dict()
    patients = [{"user_id": int(u), "patient": f"Patient/{synthea_id.loc[u]}", "probability": float(s),
                 "input_resources": inputs.get(int(u), [])}
                for u, s in zip(ids, scores)]

    out = (out_root / run_id).resolve()
    out.mkdir(parents=True)
    evidence = {"outcome": OUTCOME, "threshold": threshold, "n_patients": int(len(ids)),
                "n_positive": int(y.sum()), "prevalence": float(y.mean()), "probes": probes,
                "method": "L2-regularised logistic regression on standardised features, stratified "
                          f"{cfg.cv_folds}-fold out-of-fold prediction; AUC with {cfg.n_boot} bootstrap resamples",
                "note": "Observed outcomes are used only for fitting and evaluation; they are not part of the "
                        "per-patient outputs."}
    (out / "patient_risk.json").write_text(json.dumps(_finite(patients), indent=2, allow_nan=False))
    (out / "evidence.json").write_text(json.dumps(_finite(evidence), indent=2, allow_nan=False))
    manifest = ExecutionManifest(
        run_id=run_id, kind="analysis", status="succeeded", started_at=started, ended_at=_now(),
        task_definition=f"Patient-level prediction of '{OUTCOME['definition']}' from person embeddings "
                        "(exploratory, synthetic data)",
        random_seed=cfg.seed, parameters={**cfg.model_dump(), "analysis": "patient-risk",
                                         "analysis_version": ANALYSIS_VERSION, "outcome": OUTCOME},
        dataset=inference.dataset, model=inference.model,
        preprocessing_version=preprocessing.preprocessing_version, token_vocabulary=preprocessing.token_vocabulary,
        inputs={"inference_run_id": inference_run_id, "preprocessing_run_id": preprocessing.run_id,
                "embeddings": {"file": inference.outputs["embeddings"]["file"],
                               "sha256": inference.output_checksums["embeddings.npz"]}},
        outputs={"output_dir": portable_path(out), "n_patients": len(patients)},
        output_checksums={"patient_risk.json": sha256_file(out / "patient_risk.json"),
                          "evidence.json": sha256_file(out / "evidence.json")},
        metrics={k: v.get("auc") for k, v in probes.items()},
        code=code_version(), dependencies=dependencies(), environment=execution_environment(),
        human_involvement="none", limitations=LIMITATIONS,
    )
    return out, manifest
