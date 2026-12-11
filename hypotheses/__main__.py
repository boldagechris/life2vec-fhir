"""CLI: python -m hypotheses [--inference-run ID]  -> var/analyses/<run>/ + analysis manifest

The analysis follows the dataset schema: exploratory hypotheses for synthetic-registry/1,
patient-level risk predictions for synthea-clinical/1 (hypotheses/patient_risk.py).
"""

import argparse
import json
from pathlib import Path

from provenance.manifest import ManifestStore

from provenance.environment import REPO_ROOT

from .engine import AnalysisConfig, run


def _fmt(x) -> str:
    return "undefined" if x is None else f"{x:.2f}"


def dataset_schema(store: ManifestStore, inference_run_id: str) -> str:
    inference = store.read(inference_run_id)
    generation = next(m for m in reversed(store.find(kind="data-generation"))
                      if m.dataset.checksum_sha256 == inference.dataset.checksum_sha256)
    path = Path(generation.outputs["dataset_dir"])
    path = path if path.is_absolute() else REPO_ROOT / path
    return json.loads((path / "manifest.json").read_text()).get("schema_version", "synthetic-registry/1")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m hypotheses")
    parser.add_argument("--inference-run")
    parser.add_argument("--var", type=Path, default=Path("var"), help="workspace root")
    args = parser.parse_args()
    store = ManifestStore(args.var / "manifests")
    run_id = args.inference_run or store.find(kind="inference")[-1].run_id
    if dataset_schema(store, run_id) == "synthea-clinical/1":
        from .patient_risk import run as run_risk

        out, manifest = run_risk(store, run_id, out_root=args.var / "analyses")
        store.write(manifest)
        evidence = json.loads((out / "evidence.json").read_text())
        print(f"patient-level risk for {evidence['n_patients']} patients ({evidence['outcome']['name']}, "
              f"prevalence {evidence['prevalence']:.2f}); AUC " +
              ", ".join(f"{k} {_fmt(v.get('auc'))}" for k, v in evidence["probes"].items()))
        print(f"manifest run {manifest.run_id} -> {out}")
        return
    out, manifest = run(store, run_id, AnalysisConfig(), out_root=args.var / "analyses")
    store.write(manifest)
    for h in json.loads((out / "hypotheses.json").read_text()):
        print(f"{h['id']} [{'model+' if h['model_signal_significant'] else 'model?'} "
              f"{'source+' if h['source_data_supports'] else 'source?'}] {h['variables']['exposure']['name']} -> "
              f"{h['variables']['outcome']['name']}: RR {_fmt(h['effect_size']['source_rr_crude'])} "
              f"q={h['uncertainty']['q_bh']:.3f} | truth: {h['ground_truth_check']}")
    print("probe AUC:", json.dumps(manifest.metrics))
    print(f"manifest={store.path(manifest.run_id)}")


if __name__ == "__main__":
    main()
