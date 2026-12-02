"""Multi-project management through the dashboard API (/api/library), the neutral editor API, the CLI and the thesis isolation."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app

from mixed_fixtures import build

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "data" / "sample" / "demo_project.sqlite"


def sha(path) -> str:
    """Hash of the logical content (a WAL checkpoint may legitimately rewrite file bytes without changing any row)."""
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    try:
        h = hashlib.sha256()
        for line in conn.iterdump():
            h.update(line.encode("utf-8"))
        return h.hexdigest()
    finally:
        conn.close()


def client(tmp_path, project=None):
    db = project or tmp_path / "start.sqlite"
    if not Path(db).exists():
        build("gnss", db)
    app = create_app(db, thesis_db=tmp_path / "thesis.sqlite", editor_db=tmp_path / "editor.sqlite", library=tmp_path / "lib")
    return TestClient(app), Path(db).resolve()


def test_library_api_full_cycle_and_open_switches_the_served_project(tmp_path):
    c, start = client(tmp_path)
    r = c.get("/api/library/projects")
    assert r.status_code == 200 and r.json()["root"] == str(tmp_path / "lib") and not (tmp_path / "lib").exists()
    rows = r.json()["projects"]
    assert len(rows) == 1 and rows[0]["current"] and rows[0]["external"] and rows[0]["n_points"] > 0
    started_name = c.get("/api/project").json()["name"]
    # create (without opening): served project unchanged
    r = c.post("/api/library/projects", json={"name": "Site A", "crs": "EPSG:4547"})
    assert r.status_code == 201 and r.json()["key"] == "Site-A" and r.json()["crs"] == "EPSG:4547"
    assert c.get("/api/project").json()["name"] == started_name
    assert c.post("/api/library/projects", json={"name": "site a"}).status_code == 409
    assert c.post("/api/library/projects", json={"name": ""}).status_code == 400
    # open it: the dashboard now serves the new (empty) project; the recents list it
    r = c.post("/api/library/projects/Site-A/open")
    assert r.status_code == 200, r.text
    assert c.get("/api/project").json()["name"] == "Site A" and c.get("/api/project").json()["points"] == []
    cur = [p for p in c.get("/api/library/projects").json()["projects"] if p["current"]]
    assert [p["key"] for p in cur] == ["Site-A"]
    assert c.get("/api/library/recent").json()["recent"][0]["key"] == "Site-A"
    # copy / rename / search / sort
    assert c.post("/api/library/projects/Site-A/copy", json={"name": "Site B"}).status_code == 201
    assert c.post("/api/library/projects/Site-B/rename", json={"name": "Site Bee"}).json()["name"] == "Site Bee"
    assert c.post("/api/library/projects/Site-B/rename", json={"name": "Site A"}).status_code == 409
    assert [p["name"] for p in c.get("/api/library/projects", params={"q": "bee"}).json()["projects"]] == ["Site Bee"]
    names = [p["name"] for p in c.get("/api/library/projects", params={"sort": "name"}).json()["projects"]]
    assert names == sorted(names, key=str.casefold)
    assert c.get("/api/library/projects", params={"sort": "bogus"}).status_code == 400
    # the served project cannot be archived; confirm is required; archive -> restore -> delete needs the name
    assert c.post("/api/library/projects/Site-A/archive", json={"confirm": True}).status_code == 409
    assert c.post("/api/library/projects/Site-B/archive", json={}).status_code == 400
    assert c.post("/api/library/projects/Site-B/archive", json={"confirm": True}).status_code == 200
    arch = c.get("/api/library/projects", params={"archived": "true"}).json()["projects"]
    assert len(arch) == 1 and arch[0]["archived"]
    k = arch[0]["key"]
    assert c.delete(f"/api/library/projects/{k}").status_code == 400
    assert c.delete(f"/api/library/projects/{k}", params={"confirm_name": "nope"}).status_code == 400
    assert c.post(f"/api/library/projects/{k}/restore").status_code == 200
    assert c.post("/api/library/projects/Site-B/archive", json={"confirm": True}).status_code == 200
    k = c.get("/api/library/projects", params={"archived": "true"}).json()["projects"][0]["key"]
    assert c.delete(f"/api/library/projects/{k}", params={"confirm_name": "Site Bee"}).status_code == 200
    assert c.get("/api/library/projects", params={"archived": "true"}).json()["projects"] == []
    assert c.post("/api/library/projects/nope/open").status_code == 404
    assert c.post("/api/library/projects/../x/open").status_code in (404, 400)
    # renaming the served project is reflected in the page data
    assert c.post("/api/library/projects/Site-A/rename", json={"name": "Site A2"}).status_code == 200
    assert c.get("/api/project").json()["name"] == "Site A2"
    # opening a file that is not a CtrlNet project leaves the served project alone
    (tmp_path / "lib" / "junk.sqlite").write_text("garbage", encoding="utf-8")
    bad = c.post("/api/library/projects/junk/open")
    assert bad.status_code == 422 and c.get("/api/project").json()["name"] == "Site A2"
    rows = {p["key"]: p for p in c.get("/api/library/projects").json()["projects"]}
    assert rows["junk"]["status"] == "unreadable"
    # go back to the first project: its scenarios and observations are intact (nothing was shared or lost)
    back = c.post(f"/api/library/projects/{[p['key'] for p in rows.values() if p['external']][0]}/open")
    assert back.status_code == 200 and c.get("/api/project").json()["name"] == started_name
    assert len(c.get("/api/project").json()["observations"]) > 0


def test_open_does_not_write_to_the_project_files(tmp_path):
    c, start = client(tmp_path)
    lib_file = Path(c.post("/api/library/projects", json={"name": "Quiet"}).json()["path"])
    before = (sha(start), sha(lib_file))
    assert c.post("/api/library/projects/Quiet/open").status_code == 200
    ext = [p["key"] for p in c.get("/api/library/projects").json()["projects"] if p["external"]][0]
    assert c.post(f"/api/library/projects/{ext}/open").status_code == 200
    assert c.get("/api/library/projects").status_code == 200
    # (the dashboard's own /api/project stores a result snapshot on first read - existing behaviour, not exercised here)
    after = (sha(start), sha(lib_file))
    assert before == after


def test_each_library_project_keeps_its_own_results(tmp_path):
    """Two projects served one after the other never see each other's scenarios or cached results."""
    c, start = client(tmp_path)
    first = c.get("/api/scenarios").json()
    r1 = c.get("/api/project").json()
    copy = c.post(f"/api/library/projects/{[p['key'] for p in c.get('/api/library/projects').json()['projects']][0]}/copy",
                  json={"name": "Copy of start"}).json()
    c.post("/api/library/projects", json={"name": "Empty one", "open": True})
    assert c.get("/api/project").json()["points"] == [] and c.get("/api/project").json()["name"] == "Empty one"
    assert c.post(f"/api/library/projects/{copy['key']}/open").status_code == 200
    r2 = c.get("/api/project").json()
    assert r2["points"] == r1["points"] and len(r2["observations"]) == len(r1["observations"])
    assert [s["id"] for s in c.get("/api/scenarios").json()["scenarios"]] == [s["id"] for s in first["scenarios"]]


def test_demo_sample_is_never_modified_by_listing_or_opening(tmp_path):
    if not DEMO.exists():
        pytest.skip("demo sample missing")
    before = sha(DEMO)
    c = TestClient(create_app(DEMO, thesis_db=tmp_path / "t.sqlite", editor_db=tmp_path / "e.sqlite", library=tmp_path / "lib"))
    rows = c.get("/api/library/projects").json()["projects"]
    assert rows[0]["current"] and rows[0]["n_points"] == 11 and rows[0]["crs"] == "EPSG:32650"
    key = rows[0]["key"]
    assert c.post(f"/api/library/projects/{key}/open").status_code == 200
    assert sha(DEMO) == before
    assert c.post(f"/api/library/projects/{key}/archive", json={"confirm": True}).status_code in (400, 409)
    assert DEMO.is_file() and sha(DEMO) == before


# ------------------------------------------------------------------------------------------------ editor
def test_editor_named_projects_management(tmp_path):
    c, _ = client(tmp_path)
    assert c.post("/api/editor/projects/save", json={"name": "P1"}).status_code == 200
    assert c.post("/api/editor/projects/copy", json={"name": "P1", "new_name": "P2"}).status_code == 201
    assert c.post("/api/editor/projects/copy", json={"name": "P1", "new_name": "p2"}).status_code == 409
    assert c.post("/api/editor/projects/copy", json={"name": "nope", "new_name": "X"}).status_code == 404
    r = c.post("/api/editor/projects/rename", json={"name": "P2", "new_name": "P3"})
    assert r.status_code == 200 and r.json()["project"]["saved_name"] == "P3"
    assert c.post("/api/editor/projects/rename", json={"name": "P3", "new_name": "P1"}).status_code == 409
    rows = c.get("/api/editor/projects").json()["projects"]
    assert {p["name"] for p in rows} == {"P1", "P3"} and all({"crs", "n_points", "n_observations", "created_at", "updated_at"} <= set(p) for p in rows)
    assert [p["name"] for p in c.get("/api/editor/projects", params={"q": "p3"}).json()["projects"]] == ["P3"]
    assert [p["name"] for p in c.get("/api/editor/projects", params={"sort": "name", "order": "desc"}).json()["projects"]] == ["P3", "P1"]
    assert c.get("/api/editor/projects", params={"sort": "x"}).status_code == 400
    # archive needs confirm; archived projects leave the lists, cannot be loaded or overwritten by name
    assert c.post("/api/editor/projects/archive", json={"name": "P3"}).status_code == 400
    assert c.post("/api/editor/projects/archive", json={"name": "P3", "confirm": True}).status_code == 200
    assert [p["name"] for p in c.get("/api/editor/projects").json()["projects"]] == ["P1"]
    assert [p["name"] for p in c.get("/api/editor/projects", params={"archived": "true"}).json()["projects"]] == ["P3"]
    assert c.post("/api/editor/projects/load", json={"name": "P3"}).status_code == 409
    assert c.post("/api/editor/projects/save", json={"name": "P3"}).status_code == 409
    assert c.post("/api/editor/projects/copy", json={"name": "P3", "new_name": "P4"}).status_code == 409
    assert c.post("/api/editor/projects/purge", json={"name": "P1", "confirm_name": "P1"}).status_code == 400  # not archived
    assert c.post("/api/editor/projects/purge", json={"name": "P3", "confirm_name": "p3"}).status_code == 400
    assert c.post("/api/editor/projects/restore", json={"name": "P3"}).status_code == 200
    assert c.post("/api/editor/projects/restore", json={"name": "P3"}).status_code == 409
    assert c.post("/api/editor/projects/load", json={"name": "P3"}).status_code == 200
    assert c.get("/api/editor/projects/recent").json()["recent"][0]["name"] == "P3"
    c.post("/api/editor/projects/archive", json={"name": "P3", "confirm": True})
    assert c.post("/api/editor/projects/purge", json={"name": "P3", "confirm_name": "P3"}).status_code == 200
    assert c.get("/api/editor/projects", params={"archived": "true"}).json()["projects"] == []
    assert [p["name"] for p in c.get("/api/editor/projects").json()["projects"]] == ["P1"]


def test_editor_database_of_an_older_version_is_upgraded_in_place(tmp_path):
    db = tmp_path / "editor.sqlite"
    from ctrlnet.webmap.editor_service import EditorRepository
    EditorRepository(db)  # old schema: no archived_at / opened_at
    conn = sqlite3.connect(db)
    state = {"name": "老工程", "points": [{"id": "p1", "name": "A", "x": 1, "y": 2}], "lines": [], "angles": []}
    conn.execute("INSERT INTO thesis_projects(name,state_json,created_at,updated_at) VALUES(?,?,?,?)",
                 ("老工程", json.dumps(state), "2025-01-01T00:00:00+00:00", "2025-02-01T00:00:00+00:00"))
    conn.commit()
    assert "archived_at" not in {r[1] for r in conn.execute("PRAGMA table_info(thesis_projects)")}
    conn.close()
    app = create_app(tmp_path / "s.sqlite" if (tmp_path / "s.sqlite").exists() else _build(tmp_path / "s.sqlite"),
                     thesis_db=tmp_path / "t.sqlite", editor_db=db, library=tmp_path / "lib")
    c = TestClient(app)
    assert [p["name"] for p in c.get("/api/editor/projects").json()["projects"]] == ["老工程"]
    row = c.get("/api/editor/projects").json()["projects"][0]
    assert row["n_points"] == 1 and row["created_at"].startswith("2025-01-01") and row["last_opened_at"] is None
    assert c.post("/api/editor/projects/archive", json={"name": "老工程", "confirm": True}).status_code == 200
    assert c.get("/api/editor/projects").json()["projects"] == []
    assert c.post("/api/editor/projects/restore", json={"name": "老工程"}).status_code == 200
    assert c.post("/api/editor/projects/load", json={"name": "老工程"}).status_code == 200


def _build(path):
    build("gnss", path)
    return path


def test_thesis_mode_projects_are_untouched(tmp_path):
    """The thesis router has no management routes and its database never gets the new columns."""
    c, _ = client(tmp_path)
    for tail in ("rename", "copy", "archive", "restore", "purge"):
        assert c.post(f"/api/thesis/projects/{tail}", json={"name": "T1", "new_name": "T2", "confirm": True}).status_code in (404, 405)
    assert c.get("/api/thesis/projects/recent").status_code in (404, 405, 422)
    assert c.post("/api/thesis/projects/save", json={"name": "T1"}).status_code == 200
    assert [p["name"] for p in c.get("/api/thesis/projects").json()["projects"]] == ["T1"]
    assert c.post("/api/thesis/projects/load", json={"name": "T1"}).status_code == 200
    assert c.post("/api/thesis/projects/rename", json={"name": "T1", "new_name": "T2"}).status_code in (404, 405)
    cols = {r[1] for r in sqlite3.connect(tmp_path / "thesis.sqlite").execute("PRAGMA table_info(thesis_projects)")}
    assert cols == {"name", "state_json", "created_at", "updated_at"}
    keys = set(c.get("/api/thesis/projects").json()["projects"][0])
    assert keys == {"name", "created_at", "updated_at", "n_points", "n_lines", "n_angles", "grade"}


def test_editor_concurrent_saves_and_copies(tmp_path):
    import threading
    c, _ = client(tmp_path)
    c.post("/api/editor/projects/save", json={"name": "Base"})
    codes = []

    def cp(i):
        codes.append(c.post("/api/editor/projects/copy", json={"name": "Base", "new_name": f"C{i % 4}"}).status_code)

    ts = [threading.Thread(target=cp, args=(i,)) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes.count(201) == 4 and codes.count(409) == 8
    assert sorted(p["name"] for p in c.get("/api/editor/projects").json()["projects"]) == ["Base", "C0", "C1", "C2", "C3"]


# ------------------------------------------------------------------------------------------------ CLI
def test_cli_projects(tmp_path, capsys):
    from ctrlnet.cli import main
    lib = str(tmp_path / "lib")
    base = ["projects"]
    assert main(base + ["new", "站点 A", "--crs", "EPSG:4547", "--library", lib, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["key"] == "站点-A"
    assert main(base + ["copy", "站点-A", "站点 A 副本", "--library", lib]) == 0
    capsys.readouterr()
    assert main(base + ["list", "--library", lib, "--sort", "name"]) == 0
    out = capsys.readouterr().out
    assert "站点-A" in out and "站点-A-副本" in out and "EPSG:4547" in out
    assert main(base + ["list", "--library", lib, "--q", "副本", "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)] == ["站点-A-副本"]
    assert main(base + ["rename", "站点-A-副本", "站点 B", "--library", lib]) == 0
    assert main(base + ["rename", "站点-A-副本", "站点 A", "--library", lib]) == 2  # name taken
    capsys.readouterr()
    assert main(base + ["archive", "站点-A-副本", "--library", lib]) == 2  # needs --yes
    assert "确认" in capsys.readouterr().err
    assert main(base + ["archive", "站点-A-副本", "--yes", "--library", lib, "--json"]) == 0
    akey = json.loads(capsys.readouterr().out)["key"]
    assert main(base + ["list", "--archived", "--library", lib, "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)] == [akey]
    assert main(base + ["purge", akey, "--confirm-name", "wrong", "--library", lib]) == 2
    assert main(base + ["restore", akey, "--library", lib, "--json"]) == 0
    capsys.readouterr()
    assert main(base + ["opened", "站点-A", "--library", lib]) == 0
    capsys.readouterr()
    assert main(base + ["recent", "--library", lib, "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)] == ["站点-A"]
    assert main(base + ["info", "nope", "--library", lib]) == 2
    assert main(base + ["archive", "站点-A-副本", "--yes", "--library", lib]) == 0
    assert main(base + ["purge", [p.stem for p in (Path(lib) / ".archive").glob("*.sqlite")][0], "--confirm-name", "站点 B",
                         "--library", lib]) == 0
    assert not list((Path(lib) / ".archive").glob("*"))
