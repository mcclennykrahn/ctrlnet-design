"""Project library (multi-project management): metadata, search/sort, create/copy/rename/archive/restore/purge, recents,
isolation, concurrency, old-archive compatibility."""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import sqlite3
import threading
from pathlib import Path

import pytest

from ctrlnet.library import Library, LibraryError, inspect_project_file
from ctrlnet.store import connect, get_scenario, list_scenarios, load_project

from mixed_fixtures import build


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make(root: Path, key: str, kind: str = "gnss") -> Path:
    path = root / f"{key}.sqlite"
    build(kind, path)
    c = connect(path)  # fold the WAL into the main file so byte comparisons and copies are exact
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    return path


def test_listing_never_creates_files_and_metadata_matches_the_store(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    assert lib.list() == [] and lib.recent() == [] and not root.exists()
    make(root, "g")
    make(root, "lev", "leveling")
    before = {p.name: sha(p) for p in root.iterdir()}
    rows = {r["key"]: r for r in lib.list()}
    assert set(rows) == {"g", "lev"}
    proj = load_project(root / "g.sqlite")
    sc = list_scenarios(root / "g.sqlite", proj["id"])
    g = rows["g"]
    assert g["status"] == "ok" and g["name"] == proj["name"] and g["crs"] == proj.get("crs")
    assert g["n_points"] == len(proj["points"]) and g["n_scenarios"] == len(sc) and g["n_projects"] == 1
    n_obs = len(get_scenario(root / "g.sqlite", sc[-1]["id"])["observations"])
    assert g["n_observations"] == n_obs == g["n_observations_total"] and "gnss3d" in g["kinds"]
    assert g["created_at"] and g["updated_at"] and g["size_bytes"] > 0
    after = {p.name: sha(p) for p in root.iterdir() if p.suffix == ".sqlite"}
    assert {k: v for k, v in before.items() if k.endswith(".sqlite")} == after  # reading wrote nothing
    assert not any(p.name.startswith(".library") for p in root.iterdir())


def test_unreadable_and_old_files_are_listed_not_fatal(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    (root / "text.sqlite").write_text("not a database", encoding="utf-8")
    sqlite3.connect(root / "other.sqlite").executescript("CREATE TABLE t(x); INSERT INTO t VALUES (1);")
    (root / "empty.sqlite").write_bytes(b"")
    old = sqlite3.connect(root / "old.sqlite")  # a pre-metadata archive: no description / updated_at / scenarios columns
    old.executescript("""CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, crs TEXT, created_at TEXT NOT NULL);
        INSERT INTO projects VALUES ('p1','旧存档','EPSG:4547','2025-01-02T03:04:05+00:00');
        CREATE TABLE points(project_id TEXT, name TEXT, e REAL, n REAL); INSERT INTO points VALUES ('p1','A',1,2);""")
    old.commit()
    old.close()
    rows = {r["key"]: r for r in Library(root).list()}
    assert rows["text"]["status"] == "unreadable" and rows["other"]["status"] == "unreadable"
    assert "projects" in rows["other"]["error"] and rows["empty"]["status"] == "unreadable"
    o = rows["old"]
    assert o["status"] == "ok" and o["name"] == "旧存档" and o["crs"] == "EPSG:4547" and o["n_points"] == 1
    assert o["n_scenarios"] is None and o["n_observations"] is None and o["updated_at"]
    assert (root / "text.sqlite").read_text(encoding="utf-8") == "not a database"


def test_search_and_sort(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    lib.create("Beta 站", crs="EPSG:32650")
    lib.create("alpha 站", crs="EPSG:4547")
    make(root, "big", "gnss")
    names = [r["name"] for r in lib.list(sort="name")]
    assert names == sorted(names, key=str.casefold) and names[0] == "alpha 站"
    assert [r["name"] for r in lib.list(sort="name", order="desc")] == names[::-1]
    assert [r["crs"] for r in lib.list(sort="crs")][0] == "EPSG:32650" or lib.list(sort="crs")[0]["crs"] is not None
    assert lib.list(sort="points")[0]["key"] == "big" and lib.list(sort="observations")[0]["key"] == "big"
    assert lib.list(sort="points", order="asc")[-1]["key"] == "big"
    assert [r["name"] for r in lib.list(q="beta")] == ["Beta 站"]
    assert [r["key"] for r in lib.list(q="4547")] == ["alpha-站"]
    assert lib.list(q="没有这个") == []
    assert len(lib.list(sort="updated")) == 3 and len(lib.list(sort="created")) == 3
    for bad in ({"sort": "size"}, {"order": "up"}):
        with pytest.raises(LibraryError):
            lib.list(**bad)


def test_copy_is_independent_and_consistent(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    src = make(root, "g")
    a_before = sha(src)
    cp = lib.copy("g", "G 副本")
    assert cp["key"] == "G-副本" and cp["name"] == "G 副本" and sha(src) == a_before  # source untouched
    assert cp["n_points"] == lib.get("g")["n_points"] and cp["n_observations"] == lib.get("g")["n_observations"]
    assert load_project(root / "G-副本.sqlite")["metadata"].get("copied_from") == "g"
    # editing the copy does not touch the original and vice versa
    from ctrlnet.store import update_observations
    sid = list_scenarios(root / "G-副本.sqlite", load_project(root / "G-副本.sqlite")["id"])[-1]["id"]
    rows = get_scenario(root / "G-副本.sqlite", sid)["observations"][:3]
    update_observations(root / "G-副本.sqlite", sid, rows)
    assert lib.get("G-副本")["n_observations"] == 3 and lib.get("g")["n_observations"] != 3 and sha(src) == a_before
    with pytest.raises(LibraryError) as e:
        lib.copy("g", "g 副本".replace("g 副本", "G 副本"))
    assert e.value.status_code == 409
    integrity = sqlite3.connect(root / "G-副本.sqlite").execute("PRAGMA integrity_check").fetchone()[0]
    assert integrity == "ok"


def test_copy_while_another_connection_writes_is_consistent(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    src = make(root, "g")
    stop = threading.Event()
    errors: list = []

    def writer():
        from ctrlnet.store import update_project_metadata
        n = 0
        while not stop.is_set():
            try:
                update_project_metadata(src, {"tick": n})
                n += 1
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
                return

    t = threading.Thread(target=writer)
    t.start()
    try:
        for i in range(5):
            lib.copy("g", f"copy {i}")
    finally:
        stop.set()
        t.join()
    assert not errors
    for i in range(5):
        c = sqlite3.connect(root / f"copy-{i}.sqlite")
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
        c.close()


def test_rename_changes_the_display_name_only_and_names_are_unique(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    lib.create("One")
    lib.create("Two")
    r = lib.rename("One", "Uno")
    assert r["key"] == "One" and r["name"] == "Uno" and (root / "One.sqlite").is_file()
    assert load_project(root / "One.sqlite")["name"] == "Uno"
    for clash in ("Two", "two", "TWO"):
        with pytest.raises(LibraryError) as e:
            lib.rename("One", clash)
        assert e.value.status_code == 409
    assert lib.rename("One", "uno")["name"] == "uno"  # case change of its own name is allowed
    for bad in ("", "   ", "x" * 121, "a\nb"):
        with pytest.raises(LibraryError):
            lib.rename("One", bad)
    with pytest.raises(LibraryError) as e:
        lib.rename("nope", "X")
    assert e.value.status_code == 404


def test_archive_restore_purge_flow(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    p = make(root, "g")
    digest = sha(p)
    with pytest.raises(LibraryError, match="确认"):
        lib.archive("g")
    with pytest.raises(LibraryError, match="正在被"):
        lib.archive("g", confirm=True, in_use=[p])
    assert p.is_file()
    a = lib.archive("g", confirm=True)
    assert a["archived"] and not p.exists() and lib.list() == [] and a["original_key"] == "g" and a["archived_at"]
    arch = lib.list(archived=True)
    assert [r["key"] for r in arch] == [a["key"]] and sha(Path(arch[0]["path"])) == digest  # byte-identical, recoverable
    lib.create("Active H")
    with pytest.raises(LibraryError, match="先归档"):
        lib.purge("Active-H", confirm_name="Active H")
    for wrong in ("wrong", None, a["name"].upper() + "x"):
        with pytest.raises(LibraryError, match="确认"):
            lib.purge(a["key"], confirm_name=wrong)
    assert Path(arch[0]["path"]).is_file()
    # a project with the same name exists meanwhile -> restore refuses instead of overwriting
    lib.create(arch[0]["name"])
    with pytest.raises(LibraryError) as e:
        lib.restore(a["key"])
    assert e.value.status_code == 409 and Path(arch[0]["path"]).is_file()
    lib.rename(lib.list(q=arch[0]["name"])[0]["key"], "Taken name")
    r = lib.restore(a["key"])
    assert r["name"] == arch[0]["name"] and r["key"] == "g"  # back under its original key
    assert sha(root / f"{r['key']}.sqlite") == digest and not lib.list(archived=True)
    pur = lib.archive(r["key"], confirm=True)
    out = lib.purge(pur["key"], confirm_name=pur["name"])
    assert out["purged"] == pur["key"] and not lib.list(archived=True)
    assert not list((root / ".archive").glob("*"))


def test_archive_refuses_a_project_with_an_open_writer(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    p = make(root, "g")
    holder = sqlite3.connect(p, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        import ctrlnet.library as L
        old = L.BUSY_SECONDS
        L.BUSY_SECONDS = 0.3
        try:
            with pytest.raises(LibraryError) as e:
                lib.archive("g", confirm=True)
        finally:
            L.BUSY_SECONDS = old
        assert e.value.status_code == 409 and p.is_file()
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert lib.archive("g", confirm=True)["archived"]


def test_keys_cannot_escape_the_library(tmp_path):
    lib = Library(tmp_path / "lib")
    lib.create("A")
    secret = tmp_path / "secret.sqlite"
    secret.write_bytes(b"x")
    for bad in ("../secret", "..", "a/b", "a\\b", ".hidden", "", "/etc/passwd", "x\0y"):
        for call in (lambda k: lib.get(k), lambda k: lib.rename(k, "Z"), lambda k: lib.copy(k, "Z"),
                     lambda k: lib.archive(k, confirm=True), lambda k: lib.restore(k), lambda k: lib.purge(k, confirm_name="x")):
            with pytest.raises(LibraryError):
                call(bad)
    assert secret.read_bytes() == b"x"


def test_external_files_are_registered_not_moved(tmp_path):
    lib = Library(tmp_path / "lib")
    ext = make(tmp_path / "elsewhere", "demo")
    digest = sha(ext)
    lib.record_open(ext)
    rows = lib.list()
    assert len(rows) == 1 and rows[0]["external"] and rows[0]["key"].startswith("ext-")
    with pytest.raises(LibraryError, match="库外"):
        lib.archive(rows[0]["key"], confirm=True)
    cp = lib.copy(rows[0]["key"], "Demo copy")
    assert not cp["external"] and sha(ext) == digest
    assert lib.rename(rows[0]["key"], "Demo renamed")["name"] == "Demo renamed"
    assert ext.is_file()


def test_recent_order_limit_and_missing_files(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    keys = [lib.create(f"P{i}")["key"] for i in range(25)]
    for k in keys:
        lib.record_open(root / f"{k}.sqlite")
    lib.record_open(root / f"{keys[3]}.sqlite")
    rec = lib.recent(30)
    assert len(rec) == 20 and rec[0]["key"] == keys[3] and rec[1]["key"] == keys[24]
    assert len({r["key"] for r in rec}) == 20
    lib.archive(keys[24], confirm=True)
    assert keys[24] not in [r["key"] for r in lib.recent(30)]  # archived projects leave the recents
    (root / f"{keys[23]}.sqlite").unlink()
    assert keys[23] not in [r["key"] for r in lib.recent(30)]
    assert all(r["last_opened_at"] for r in lib.recent(5))
    assert [r["key"] for r in lib.list(sort="opened")][0] == keys[3]


def test_operations_on_one_project_never_change_another(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    a, b = make(root, "a"), make(root, "b", "leveling")
    da, db_ = sha(a), sha(b)
    lib.copy("a", "A2")
    lib.rename("a", "A renamed")
    lib.archive("A2".replace("A2", "A2"), confirm=True)
    assert sha(b) == db_ and lib.get("b")["name"] == load_project(b)["name"]
    lib.restore(lib.list(archived=True)[0]["key"])
    assert sha(b) == db_ and da != sha(a)  # only the renamed one changed


def test_concurrent_creates_are_serialised_threads(tmp_path):
    lib = Library(tmp_path / "lib")
    results: list = []

    def make_one(name):
        try:
            results.append(("ok", Library(lib.root).create(name)["key"]))
        except LibraryError as exc:
            results.append(("err", exc.status_code))

    threads = [threading.Thread(target=make_one, args=("Same",)) for _ in range(8)]
    threads += [threading.Thread(target=make_one, args=(f"Own {i}",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ok = [r for r in results if r[0] == "ok"]
    assert sum(1 for r in results if r == ("err", 409)) == 7 and len(ok) == 9
    names = [r["name"] for r in lib.list()]
    assert sorted(names) == sorted(["Same"] + [f"Own {i}" for i in range(8)])


def _proc_create(args):
    root, names = args
    out = []
    for n in names:
        try:
            out.append(Library(root).create(n)["key"])
        except LibraryError as exc:
            out.append(f"err{exc.status_code}")
    return out


def test_concurrent_processes_share_one_library(tmp_path):
    root = tmp_path / "lib"
    # names that slug to the same file stem ("a-b" / "a b" / "a_b" all differ as names but collide as stems)
    batches = [(str(root), [f"proc{p} item{i}" for i in range(4)] + ["a b", "a-b", "a_b"]) for p in range(4)]
    with multiprocessing.get_context("fork").Pool(4) as pool:
        out = pool.map(_proc_create, batches)
    flat = [k for o in out for k in o]
    ok = [k for k in flat if not k.startswith("err")]
    assert len(ok) == len(set(ok)) == 16 + 3  # every created project got its own file; the duplicated names failed with 409
    assert flat.count("err409") == 4 * 3 - 3
    assert len(list(root.glob("*.sqlite"))) == 19
    reg = Library(root)
    for k in ok[:5]:
        reg.record_open(root / f"{k}.sqlite")
    assert json.loads((root / ".library.json").read_text(encoding="utf-8"))["recent"]


def _proc_open(args):
    root, paths = args
    lib = Library(root)
    for p in paths:
        lib.record_open(p)


def test_concurrent_recent_registry_is_never_corrupt(tmp_path):
    root = tmp_path / "lib"
    lib = Library(root)
    keys = [lib.create(f"R{i}")["key"] for i in range(6)]
    paths = [str(root / f"{k}.sqlite") for k in keys]
    with multiprocessing.get_context("fork").Pool(4) as pool:
        pool.map(_proc_open, [(str(root), paths * 5) for _ in range(4)])
    data = json.loads((root / ".library.json").read_text(encoding="utf-8"))
    assert sorted(r["path"] for r in data["recent"]) == sorted(paths)
    assert not list(root.glob(".library.json.*.tmp"))


def test_restore_leaves_no_sidecars_in_the_archive(tmp_path):
    lib = Library(tmp_path / "lib")
    lib.create("Alpha")
    lib.create("Beta")
    a = lib.archive("Alpha", confirm=True)
    lib.list(archived=True)  # read-only listing may create -wal/-shm next to the archived file
    lib.restore(a["key"])
    assert not list((tmp_path / "lib" / ".archive").glob("*"))
