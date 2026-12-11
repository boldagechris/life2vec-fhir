"""CLI: python -m hypotheses [--inference-run ID]  -> var/analyses/<run>/ + analysis manifest"""

import argparse
import json
from pathlib import Path

from provenance.manifest import ManifestStore

from .engine import AnalysisConfig, run


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m hypotheses")
    parser.add_argument("--inference-run")
    parser.add_argument("--manifests", type=Path, default=Path("var/manifests"))
    args = parser.parse_args()
    store = ManifestStore(args.manifests)
    run_id = args.inference_run or store.find(kind="inference")[-1].run_id
    out, manifest = run(store, run_id, AnalysisConfig())
    store.write(manifest)
    for h in json.loads((out / "hypotheses.json").read_text()):
        print(f"{h['id']} [{'model+' if h['model_signal_significant'] else 'model?'} "
              f"{'source+' if h['source_data_supports'] else 'source?'}] {h['variables']['exposure']['name']} -> "
              f"{h['variables']['outcome']['name']}: RR {h['effect_size']['source_rr_crude']:.2f} "
              f"q={h['uncertainty']['q_bh']:.3f} | truth: {h['ground_truth_check']}")
    print("probe AUC:", json.dumps(manifest.metrics))
    print(f"manifest={store.path(manifest.run_id)}")


if __name__ == "__main__":
    main()
