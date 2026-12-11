"""CLI: python -m data.synthetic --n-persons 1000 --seed 42 --out var/datasets"""

import argparse
import json
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from provenance.environment import code_version, dependencies, execution_environment, portable_path
from provenance.manifest import DatasetRef, ExecutionManifest, ManifestStore

from .generator import GeneratorConfig, generate


def data_generation_manifest(cfg: GeneratorConfig, dataset_manifest: dict, started: str, out: Path) -> ExecutionManifest:
    return ExecutionManifest(
        run_id=str(uuid.uuid4()), kind="data-generation", status="succeeded",
        started_at=started, ended_at=dataset_manifest["generated_at"],
        task_definition="Deterministic simulation of a SYNTHETIC longitudinal registry population",
        random_seed=cfg.seed, parameters=asdict(cfg),
        dataset=DatasetRef(dataset_id=dataset_manifest["dataset_id"], version=dataset_manifest["version"],
                           checksum_sha256=dataset_manifest["checksum"]["value"], synthetic=True),
        preprocessing_version=None, token_vocabulary=None, inputs={},
        outputs={"dataset_dir": portable_path(out), "tables": dataset_manifest["tables"]},
        output_checksums={**{t["file"]: t["sha256"] for t in dataset_manifest["tables"].values()},
                          "dataset": dataset_manifest["checksum"]["value"]},
        code=code_version(), dependencies=dependencies(), environment=execution_environment(),
        human_involvement="none", limitations=dataset_manifest["known_limitations"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a SYNTHETIC longitudinal registry dataset")
    parser.add_argument("--n-persons", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("var/datasets"))
    parser.add_argument("--manifests", type=Path, default=Path("var/manifests"))
    args = parser.parse_args()
    cfg = GeneratorConfig(n_persons=args.n_persons, seed=args.seed)
    started = datetime.now(timezone.utc).isoformat()
    out = generate(cfg, args.out)
    manifest = data_generation_manifest(cfg, json.loads((out / "manifest.json").read_text()), started, out)
    path, _ = ManifestStore(args.manifests).write(manifest)
    print(out)
    print(f"manifest={path}")


if __name__ == "__main__":
    main()
