"""Local background jobs with observable states (queued -> running -> succeeded | failed).

Jobs run the project CLIs as subprocesses, one at a time: upstream life2vec-light changes the
process working directory, so model code must never run inside the API process. Job state is
application data in SQLite (not FHIR); every step's execution manifest is linked by run id.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from provenance.environment import REPO_ROOT

MANIFEST_LINE = re.compile(r"^manifest=(.+)$", re.M)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobRunner:
    def __init__(self, var_root: Path):
        self.var = var_root.resolve()
        self.var.mkdir(parents=True, exist_ok=True)
        self.db = self.var / "app.db"
        self._lock = threading.Lock()
        self._queue: list[str] = []
        self._wake = threading.Event()
        with self._conn() as c:
            c.execute("""create table if not exists jobs (id text primary key, kind text, status text,
                         created_at text, started_at text, ended_at text, request text, steps text,
                         run_ids text, error text)""")
            # Jobs interrupted by an API restart can never finish
            c.execute("update jobs set status='failed', error='interrupted by API restart', ended_at=? "
                      "where status in ('queued','running')", (_now(),))
        threading.Thread(target=self._worker, daemon=True).start()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        return conn

    def submit(self, kind: str, request: dict, steps: list[tuple[str, list[str]]]) -> dict:
        job_id = str(uuid.uuid4())
        with self._conn() as c:
            c.execute("insert into jobs values (?,?,?,?,?,?,?,?,?,?)",
                      (job_id, kind, "queued", _now(), None, None, json.dumps(request),
                       json.dumps([{"name": n, "argv": a, "status": "pending"} for n, a in steps]), "[]", None))
        with self._lock:
            self._queue.append(job_id)
        self._wake.set()
        return self.get(job_id)

    def get(self, job_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("select * from jobs where id=?", (job_id,)).fetchone()
        return _row(row) if row else None

    def all(self) -> list[dict]:
        with self._conn() as c:
            return [_row(r) for r in c.execute("select * from jobs order by created_at desc")]

    def _update(self, job_id: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in fields.values()]
        with self._conn() as c:
            c.execute(f"update jobs set {cols} where id=?", (*vals, job_id))

    def _worker(self) -> None:
        while True:
            self._wake.wait()
            with self._lock:
                job_id = self._queue.pop(0) if self._queue else None
                if not self._queue:
                    self._wake.clear()
            if job_id:
                self._run(job_id)

    def _run(self, job_id: str) -> None:
        job = self.get(job_id)
        steps, run_ids = job["steps"], []
        self._update(job_id, status="running", started_at=_now())
        for step in steps:
            step["status"] = "running"
            self._update(job_id, steps=steps)
            proc = subprocess.run([sys.executable, *step["argv"]], cwd=REPO_ROOT, capture_output=True, text=True)
            step["exit_code"] = proc.returncode
            step["log_tail"] = (proc.stdout + proc.stderr)[-4000:]
            for path in MANIFEST_LINE.findall(proc.stdout):
                run_ids.append(Path(path.strip()).stem)
            step["status"] = "succeeded" if proc.returncode == 0 else "failed"
            self._update(job_id, steps=steps, run_ids=run_ids)
            if proc.returncode != 0:
                self._update(job_id, status="failed", ended_at=_now(), error=f"step '{step['name']}' failed")
                return
        self._update(job_id, status="succeeded", ended_at=_now())


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("request", "steps", "run_ids"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d
