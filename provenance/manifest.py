"""Immutable, machine-readable execution manifests (spec §7).

A manifest is written exactly once to ``var/manifests/<run_id>.json``, made read-only, and
never rewritten. Its SHA-256 supports integrity checking only: a hash shows that a file is
unchanged since the hash was recorded, not who produced it (no authenticity claim).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MANIFEST_SCHEMA = "life2vec-fhir/execution-manifest/1"
INTEGRITY_NOTE = ("SHA-256 values support integrity checking (detecting modification). They are not "
                  "signatures and do not prove authenticity or origin.")

RunKind = Literal["data-generation", "preprocessing", "training", "evaluation", "inference", "analysis"]


class DatasetRef(BaseModel):
    dataset_id: str
    version: str
    checksum_sha256: str
    synthetic: bool


class ModelRef(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    model_id: str
    version: str
    checkpoint_sha256: str


class ExecutionManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_schema: Literal["life2vec-fhir/execution-manifest/1"] = MANIFEST_SCHEMA
    run_id: str
    kind: RunKind
    status: Literal["succeeded", "failed"]
    started_at: str
    ended_at: str
    task_definition: str
    random_seed: int | None
    parameters: dict
    dataset: DatasetRef
    model: ModelRef | None = None
    preprocessing_version: str | None
    token_vocabulary: dict | None
    inputs: dict
    outputs: dict
    output_checksums: dict[str, str] = Field(description="output name -> SHA-256")
    metrics: dict = Field(default_factory=dict)
    code: dict
    dependencies: dict
    environment: dict
    human_involvement: str
    limitations: list[str]
    integrity_note: str = INTEGRITY_NOTE

    def check_kind_requirements(self) -> None:
        """Fields that are required only for some kinds of run."""
        needs_model = {"training", "evaluation", "inference", "analysis"}
        if self.kind in needs_model and self.model is None:
            raise ValueError(f"{self.kind} manifest {self.run_id} has no model reference")
        if self.kind in {"training", "evaluation", "inference"}:
            if not self.preprocessing_version or not self.token_vocabulary:
                raise ValueError(f"{self.kind} manifest {self.run_id} lacks preprocessing/vocabulary version")
        if self.status == "succeeded" and self.kind != "evaluation" and not self.output_checksums:
            raise ValueError(f"succeeded {self.kind} manifest {self.run_id} records no output checksum")


def parse(data: dict) -> ExecutionManifest:
    """Validate a manifest dict (schema + kind-specific requirements)."""
    manifest = ExecutionManifest.model_validate(data)
    manifest.check_kind_requirements()
    return manifest


def canonical_bytes(manifest: ExecutionManifest) -> bytes:
    return (json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n").encode()


class ManifestStore:
    """Write-once manifest directory."""

    def __init__(self, root: Path = Path("var/manifests")):
        self.root = root

    def path(self, run_id: str) -> Path:
        return self.root / f"{run_id}.json"

    def write(self, manifest: ExecutionManifest) -> tuple[Path, str]:
        manifest.check_kind_requirements()
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path(manifest.run_id)
        data = canonical_bytes(manifest)
        # O_EXCL: refuse to overwrite an existing record
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        return path, hashlib.sha256(data).hexdigest()

    def write_if_absent(self, manifest: ExecutionManifest) -> Path:
        """For run ids reused across calls (preprocessing: one per workdir cache): keep the first
        record, but insist the outputs of a recomputation are identical to it."""
        path = self.path(manifest.run_id)
        if not path.exists():
            return self.write(manifest)[0]
        existing = self.read(manifest.run_id)
        if existing.output_checksums != manifest.output_checksums:
            raise ValueError(f"run {manifest.run_id} recomputed with different outputs: "
                             f"{existing.output_checksums} != {manifest.output_checksums}")
        return path

    def read(self, run_id: str) -> ExecutionManifest:
        return parse(json.loads(self.path(run_id).read_text()))

    def sha256(self, run_id: str) -> str:
        return hashlib.sha256(self.path(run_id).read_bytes()).hexdigest()

    def all(self) -> list[ExecutionManifest]:
        if not self.root.exists():
            return []
        return sorted((parse(json.loads(p.read_text())) for p in self.root.glob("*.json")),
                      key=lambda m: m.started_at)

    def find(self, **criteria) -> list[ExecutionManifest]:
        """Manifests whose dotted attributes equal the given values, e.g. kind="training"."""
        def get(m, dotted):
            for part in dotted.split("__"):
                m = getattr(m, part, None) if not isinstance(m, dict) else m.get(part)
            return m
        return [m for m in self.all() if all(get(m, k) == v for k, v in criteria.items())]
