"""Access to the pinned, unmodified life2vec-light checkout (third_party/life2vec-light).

Upstream code imports itself as the top-level package ``src`` and resolves every cache
path relative to the current working directory (``DATA_ROOT = Path() / "data"``).
``bootstrap()`` must run before any ``src.*`` import; ``workdir()`` isolates the caches.
See docs/upstream-analysis.md (U1, U10, U12).
"""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path

UPSTREAM_DIR = Path(__file__).resolve().parents[2] / "third_party" / "life2vec-light"
UPSTREAM_COMMIT = "9a0ef7a684c44d409c7c7799d4e30251655e66aa"

_bootstrapped = False


def bootstrap() -> None:
    global _bootstrapped
    if _bootstrapped:
        return
    if not (UPSTREAM_DIR / "src").is_dir():
        raise RuntimeError(f"life2vec-light not found at {UPSTREAM_DIR}; run `git submodule update --init`")
    # U10: upstream asserts legacy dask collections (dd.core.DataFrame); disable dask-expr
    import dask

    dask.config.set({"dataframe.query-planning": False})
    sys.path.insert(0, str(UPSTREAM_DIR))
    _bootstrapped = True


@contextmanager
def workdir(path: Path):
    """Run upstream code with ``path`` as CWD so its ``data/`` caches live there."""
    path.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield path
    finally:
        os.chdir(previous)
