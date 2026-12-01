"""Importing the web module must not open, migrate or write any project file."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "sample" / "demo_project.sqlite"


def _run(code: str, db: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, CTRLNET_DB=str(db), PYTHONPATH=str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)


def test_import_does_not_touch_project(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy2(DEMO, db)
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    proc = _run("import ctrlnet.webmap.app as m; from ctrlnet.webmap.app import create_app, build_profile; from ctrlnet.webmap.app import *; "
                "print('_default_app' in vars(m) and m._default_app is None)", db)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "True"
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert not (tmp_path / "demo.sqlite-wal").exists()


def test_app_attribute_is_built_lazily_once(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy2(DEMO, db)
    proc = _run("import ctrlnet.webmap.app as m; a = m.app; print(type(a).__name__, a is m.app, "
                "str(a.state.store.project_path))", db)
    assert proc.returncode == 0, proc.stderr
    name, same, path = proc.stdout.split()
    assert (name, same, Path(path)) == ("FastAPI", "True", db.resolve())
