"""CLI: python -m hypotheses [--inference-run ID]  -> var/analyses/<run>/ + analysis manifest"""

import argparse
import json
from pathlib import Path

from provenance.manifest import ManifestStore

from .engine import AnalysisConfig, run


def _fmt(x) -> str:
    return "undefined" if x is None else f"{x:.2f}"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m hypotheses")
    parser.add_argument("--inference-run")
    parser.add_argument("--var", type=Path, default=Path("var"), help="workspace root")
    args = parser.parse_args()
    store = ManifestStore(args.var / "manifests")
    run_id = args.inference_run or store.find(kind="inference")[-1].run_id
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
