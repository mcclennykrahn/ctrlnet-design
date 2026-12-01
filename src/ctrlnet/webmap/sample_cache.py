"""Keep the committed demo project free of serve-time writes.

The web map caches design / measured results and snapshots in the project file keyed by input
hash (which includes the engine version).  If the committed ``data/sample/demo_project.sqlite``
lacks a cache entry the dashboard needs, merely browsing it writes to the tracked binary.

``warm(client)`` requests every read endpoint the dashboard and report pages use, for each
scenario.  ``refresh_sample(path)`` warms a project in place, checkpoints the WAL, VACUUMs and
removes ``-wal``/``-shm`` side files, then warms it again and asserts nothing changed.
``tests/test_demo_sample_fresh.py`` serves a copy of the committed sample and fails when it is
stale; re-run ``python scripts/refresh_demo_sample.py`` after changing the engine or the
snapshot format.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Dict, List
from urllib.parse import quote

__all__ = ["warm", "warm_paths", "refresh_sample", "file_sha256"]


def warm_paths(scenario_ids: List[str]) -> List[str]:
    paths = ["/", "/dashboard", "/api/health", "/api/basemaps", "/api/tiles", "/api/project", "/api/layers"]
    for sid in scenario_ids:
        q = quote(sid)
        paths += [f"/api/scenario/{q}", f"/api/project?scenario={q}", f"/api/layers?scenario={q}",
                  f"/api/layers/geographic?scenario={q}", f"/api/report?scenario={q}&format=html",
                  f"/api/report.md?scenario={q}", f"/api/adjust/measured?scenario={q}"]
    if len(scenario_ids) > 1:
        paths.append(f"/api/scenarios/compare?base={quote(scenario_ids[0])}&candidate={quote(scenario_ids[1])}")
    return paths


def warm(client) -> Dict[str, int]:
    """GET every read endpoint for every scenario; returns {path: status}."""
    ids = [s["id"] for s in client.get("/api/scenarios").json()["scenarios"]]
    return {path: client.get(path).status_code for path in warm_paths(ids)}


def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _finalize(path: Path, vacuum: bool = True) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if vacuum:  # VACUUM bumps the header change counter, so only the refresh pass uses it
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        side = Path(str(path) + suffix)
        if side.exists():
            side.unlink()


def _serve_once(path: Path) -> Dict[str, int]:
    from fastapi.testclient import TestClient

    from .app import create_app

    with TestClient(create_app(path)) as client:
        return warm(client)


def refresh_sample(path: Path | str) -> Dict[str, object]:
    path = Path(path).resolve()
    before = file_sha256(path)
    status = _serve_once(path)
    _finalize(path)
    refreshed = file_sha256(path)
    _serve_once(path)
    _finalize(path, vacuum=False)
    after = file_sha256(path)
    if after != refreshed:
        raise RuntimeError("serving the refreshed sample still writes to it")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("results", "snapshots")}
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    bad = {k: v for k, v in status.items() if v >= 500}
    return {"path": str(path), "sha256_before": before, "sha256_after": after, "changed": before != after,
            "bytes": path.stat().st_size, "journal_mode": journal, "user_version": version, **counts,
            "endpoints": len(status), "server_errors": bad}
