"""Capture of code version and execution environment for execution manifests."""

from __future__ import annotations

import hashlib
import platform
import subprocess
import sys
from importlib import metadata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

KEY_PACKAGES = [
    "torch", "pytorch-lightning", "numpy", "pandas", "dask", "dask-expr", "performer-pytorch",
    "h5py", "pyarrow", "torchmetrics", "scikit-learn", "scipy", "pydantic", "setuptools",
]


def portable_path(path) -> str:
    """Repository-relative path for manifests, so records produced in the repo carry no local
    home directory. Paths outside the repository (e.g. test temp dirs) stay absolute."""
    p = Path(path).resolve()
    try:
        return p.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(p)


def _git(*args: str, cwd: Path = REPO_ROOT) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def code_version() -> dict:
    """Git commit of this repository and of the pinned life2vec-light submodule."""
    upstream = REPO_ROOT / "third_party" / "life2vec-light"
    head = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain", "--ignore-submodules=none")
    return {
        "repository": "life2vec-fhir",
        # None until the first commit exists
        "git_commit": head if head and head != "HEAD" else None,
        "git_dirty": bool(status),
        "upstream": {
            "name": "life2vec-light",
            "url": "https://github.com/carlomarxdk/life2vec-light",
            "commit": _git("rev-parse", "HEAD", cwd=upstream),
            "modified": bool(_git("status", "--porcelain", cwd=upstream)),
        },
    }


def dependencies() -> dict:
    """Versions of key packages plus a SHA-256 over the full installed distribution list."""
    installed = sorted(f"{d.metadata['Name']}=={d.version}" for d in metadata.distributions())
    key = {}
    for name in KEY_PACKAGES:
        try:
            key[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            key[name] = None
    return {
        "key_packages": key,
        "all_packages": installed,
        "all_packages_sha256": hashlib.sha256("\n".join(installed).encode()).hexdigest(),
    }


def execution_environment() -> dict:
    import torch

    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "torch_device": "cpu",
        "torch_num_threads": torch.get_num_threads(),
        "torch_deterministic_algorithms": torch.are_deterministic_algorithms_enabled(),
    }
