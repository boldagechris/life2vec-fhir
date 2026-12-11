"""CLI: python -m data.synthea --n-persons 200 --seed 42  -> var/datasets/synthea-...-n200-s42 + manifest

Runs Synthea in Docker (offline), converts its output, and records a data-generation manifest.
"""

import argparse
import uuid
from datetime import datetime, timezone
from pathlib import Path

from provenance.environment import code_version, dependencies, execution_environment, portable_path
from provenance.manifest import DatasetRef, ExecutionManifest, ManifestStore

from .convert import convert
from .runner import SyntheaConfig, run


def data_generation_manifest(cfg: SyntheaConfig, dataset_manifest: dict, started: str, out: Path,
                             console: str) -> ExecutionManifest:
    records = next((line.strip() for line in console.splitlines() if line.startswith("Records:")), None)
    return ExecutionManifest(
        run_id=str(uuid.uuid4()), kind="data-generation", status="succeeded",
        started_at=started, ended_at=dataset_manifest["generated_at"],
        task_definition="Synthea simulation of SYNTHETIC patients (fixed seeds and end date, offline), converted "
                        "to the synthea-clinical/1 event schema",
        random_seed=cfg.seed, parameters=cfg.as_dict(),
        dataset=DatasetRef(dataset_id=dataset_manifest["dataset_id"], version=dataset_manifest["version"],
                           checksum_sha256=dataset_manifest["checksum"]["value"], synthetic=True),
        preprocessing_version=None, token_vocabulary=None, inputs={},
        outputs={"dataset_dir": portable_path(out), "tables": dataset_manifest["tables"], "synthea_records": records},
        output_checksums={**{t["file"]: t["sha256"] for t in dataset_manifest["tables"].values()},
                          "dataset": dataset_manifest["checksum"]["value"]},
        code=code_version(), dependencies=dependencies(), environment=execution_environment(),
        human_involvement="none", limitations=dataset_manifest["known_limitations"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a SYNTHETIC clinical dataset with Synthea")
    parser.add_argument("--n-persons", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--var", type=Path, default=Path("var"), help="workspace root (datasets, manifests)")
    args = parser.parse_args()
    cfg = SyntheaConfig(n_persons=args.n_persons, seed=args.seed, clinician_seed=args.seed)
    started = datetime.now(timezone.utc).isoformat()
    raw = args.var / "synthea-runs" / cfg.dataset_id
    console = run(cfg, raw, cache=args.var / "cache" / "synthea")
    out = args.var / "datasets" / cfg.dataset_id
    manifest = convert(raw, out, cfg)
    path, _ = ManifestStore(args.var / "manifests").write(data_generation_manifest(cfg, manifest, started, out, console))
    print(out)
    print(f"manifest={path}")


if __name__ == "__main__":
    main()
