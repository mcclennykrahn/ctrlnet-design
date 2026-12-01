"""The committed demo sample must not change when the web map serves it (no stale caches)."""
import shutil
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app
from ctrlnet.webmap.sample_cache import file_sha256, warm

DEMO = Path(__file__).resolve().parents[1] / "data" / "sample" / "demo_project.sqlite"


def test_serving_demo_sample_writes_nothing(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy2(DEMO, db)
    before = file_sha256(db)
    with TestClient(create_app(db)) as client:
        status = warm(client)
    assert not [p for p, s in status.items() if s >= 500], status
    conn = sqlite3.connect(str(db))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    assert file_sha256(db) == before, (
        "serving the committed demo sample wrote to it (stale caches or migration); "
        "run: python scripts/refresh_demo_sample.py")


def test_demo_sample_is_migrated_wal_without_side_files():
    conn = sqlite3.connect(f"file:{DEMO}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()
    assert not Path(str(DEMO) + "-wal").exists() or Path(str(DEMO) + "-wal").stat().st_size == 0
