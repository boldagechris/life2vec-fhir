"""CLI for the life2vec model adapter. Every run writes an execution manifest.

  python -m adapters.life2vec train    --dataset DIR [--config FILE]
  python -m adapters.life2vec evaluate --dataset DIR --model DIR [--split test]
  python -m adapters.life2vec embed    --dataset DIR --model DIR
"""

import argparse
import logging
from pathlib import Path

from provenance.manifest import ManifestStore

from .pipeline import PipelineConfig, embed, evaluate, prepare, train


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m adapters.life2vec")
    parser.add_argument("command", choices=["train", "evaluate", "embed"])
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--model", type=Path, help="model directory (evaluate, embed)")
    parser.add_argument("--config", type=Path, help="pipeline config JSON (train)")
    parser.add_argument("--split", default="test")
    parser.add_argument("--evaluate", action="store_true", help="train: also evaluate the new model")
    parser.add_argument("--var", type=Path, default=Path("var"), help="workspace root (manifests, work, models, outputs)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    store = ManifestStore(args.var / "manifests")

    if args.command == "train":
        cfg = PipelineConfig.load(args.config)
    elif args.model is None:
        parser.error("--model is required")
    else:
        cfg = PipelineConfig.model_validate_json((args.model / "pipeline_config.json").read_text())
    prepared = prepare(args.dataset, cfg, var_root=args.var)
    store.write_if_absent(prepared.manifest)

    if args.command == "train":
        out, manifest = train(prepared, out_root=args.var / "models")
        print(f"model_dir={out}")
        print(f"checkpoint_sha256={manifest.output_checksums['model.pt']}")
        if args.evaluate:
            path, _ = store.write(manifest)
            print(f"manifest={path}")
            manifest = evaluate(prepared, out, args.split)
            print(manifest.model_dump_json(indent=2, include={"run_id", "metrics"}))
    elif args.command == "evaluate":
        manifest = evaluate(prepared, args.model, args.split)
        print(manifest.model_dump_json(indent=2, include={"run_id", "metrics"}))
    else:
        out, manifest = embed(prepared, args.model, out_root=args.var / "outputs")
        print(f"output_dir={out}")
        print(f"embeddings_sha256={manifest.output_checksums['embeddings.npz']}")
    path, _ = store.write(manifest)
    print(f"manifest={path}")


if __name__ == "__main__":
    main()
