"""工程库：一个目录里的多个工程文件（每个 ``.sqlite`` 是一个独立工程），带列表/搜索/排序/元数据、新建、复制、重命名、
归档/恢复/永久删除和“最近打开”。

* **隔离**：每个工程是一个独立的 SQLite 文件，工程之间不共享任何行；复制用 SQLite 在线备份接口得到一致的副本。
* **并发安全**：改动库目录结构（新建/复制/重命名/归档/恢复/删除、最近打开）的操作在 ``fcntl.flock`` 之下串行；
  注册表（``.library.json``）先写临时文件再原子替换；归档/删除一个工程文件之前先拿它的独占写锁（有别的连接在写就拒绝），
  并做 WAL checkpoint。
* **旧存档兼容**：读元数据时只做只读查询、不迁移、不写入；缺表/缺列/不是 CtrlNet 的 SQLite 文件在列表里显示为
  ``status="unreadable"``，不会让列表失败。旧版没有的字段为 ``None``。
* **删除优先可恢复**：``archive`` 把文件移到 ``.archive/``（带时间戳和元数据），``restore`` 移回；``purge`` 只作用于已归档项，
  并要求逐字输入工程名确认。库外的文件（例如 ``--project`` 指定的）只登记、不移动、不删除。
* 启动、列表、读取都不创建任何文件；目录和注册表在第一次写操作时才创建。

库目录：``CTRLNET_LIBRARY``，否则用户数据目录下的 ``ctrlnet/projects``。
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence

__all__ = ["Library", "LibraryError", "default_library_dir", "inspect_project_file", "SORT_KEYS"]

SUFFIX = ".sqlite"
SORT_KEYS = ("name", "created", "updated", "crs", "points", "observations", "opened")
MAX_RECENT = 20
MAX_NAME = 120
BUSY_SECONDS = 3.0


class LibraryError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def default_library_dir() -> Path:
    env = os.environ.get("CTRLNET_LIBRARY")
    if env:
        return Path(env).expanduser().resolve()
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return (base / "ctrlnet" / "projects").resolve()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).strip()
    text = re.sub(r"[^\w\-. ]+", "_", text, flags=re.UNICODE).strip(" ._")
    text = re.sub(r"\s+", "-", text)
    return (text or "project")[:80]


def _clean_name(name: Any) -> str:
    text = str(name or "").strip()
    if not text or len(text) > MAX_NAME:
        raise LibraryError(f"工程名须为 1–{MAX_NAME} 个字符")
    if any(ord(c) < 32 for c in text):
        raise LibraryError("工程名不能含控制字符")
    return text


def _external_key(path: Path) -> str:
    return "ext-" + hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:8]


def _ro_connect(path: Path) -> sqlite3.Connection:
    uri = "file:" + str(path).replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=BUSY_SECONDS)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def inspect_project_file(path: Path | str) -> Dict[str, Any]:
    """Read-only metadata of one project file (never migrates or writes); unreadable files come back with ``error``."""
    path = Path(path)
    out: Dict[str, Any] = {"path": str(path), "status": "ok", "error": None, "name": path.stem, "crs": None,
                           "description": None, "created_at": None, "updated_at": None, "n_points": None,
                           "n_scenarios": None, "n_observations": None, "n_observations_total": None,
                           "n_projects": None, "kinds": [], "size_bytes": None}
    try:
        st = path.stat()
        out["size_bytes"] = st.st_size
        mtime = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError as exc:
        out.update(status="unreadable", error=f"无法读取文件：{exc}")
        return out
    out["file_modified_at"] = mtime
    try:
        conn = _ro_connect(path)
    except sqlite3.Error as exc:
        out.update(status="unreadable", error=f"不是可读的 SQLite 文件：{exc}")
        return out
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "projects" not in tables:
            out.update(status="unreadable", error="不是 CtrlNet 工程文件（没有 projects 表）")
            return out
        pcols = _columns(conn, "projects")
        want = [c for c in ("id", "name", "description", "crs", "created_at", "updated_at") if c in pcols]
        rows = conn.execute(f"SELECT {','.join(want)} FROM projects ORDER BY created_at, id").fetchall()
        out["n_projects"] = len(rows)
        if rows:
            first = dict(rows[0])
            out["name"] = first.get("name") or path.stem
            out["description"] = first.get("description")
            out["crs"] = first.get("crs")
            out["created_at"] = first.get("created_at")
            stamps = [r["updated_at"] for r in rows if "updated_at" in r.keys() and r["updated_at"]]
        else:
            stamps = []
        if "points" in tables:
            out["n_points"] = conn.execute("SELECT COUNT(*) FROM points").fetchone()[0]
        if "scenarios" in tables:
            scols = _columns(conn, "scenarios")
            out["n_scenarios"] = conn.execute("SELECT COUNT(*) FROM scenarios").fetchone()[0]
            if "updated_at" in scols:
                stamps += [r[0] for r in conn.execute("SELECT updated_at FROM scenarios WHERE updated_at IS NOT NULL")]
            if "observations" in tables and out["n_scenarios"]:
                latest = conn.execute("SELECT id FROM scenarios ORDER BY COALESCE(updated_at, created_at) DESC, rowid DESC LIMIT 1").fetchone()
                out["n_observations"] = conn.execute("SELECT COUNT(*) FROM observations WHERE scenario_id=?", (latest[0],)).fetchone()[0]
                out["n_observations_total"] = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
                out["kinds"] = sorted(r[0] for r in conn.execute("SELECT DISTINCT kind FROM observations WHERE scenario_id=?", (latest[0],)))
        out["updated_at"] = max(stamps) if stamps else (out["created_at"] or mtime)
        if out["created_at"] is None:
            out["created_at"] = mtime
    except sqlite3.Error as exc:
        out.update(status="unreadable", error=f"读取失败：{exc}")
    finally:
        conn.close()
    return out


@contextmanager
def _flock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        deadline = time.monotonic() + 15.0
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise LibraryError("工程库正忙，请稍后再试", 409)
                time.sleep(0.02)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class Library:
    """工程库目录（见模块说明）。``root`` 不存在时只读操作返回空，不创建目录。"""

    def __init__(self, root: Optional[Path | str] = None) -> None:
        self.root = Path(root).expanduser().resolve() if root else default_library_dir()
        self.archive_root = self.root / ".archive"
        self.registry_path = self.root / ".library.json"
        self.lock_path = self.root / ".library.lock"

    # ---------------------------------------------------------------- registry
    def _read_registry(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("recent", [])
                data.setdefault("known", [])
                return data
        except (OSError, ValueError):
            pass
        return {"version": 1, "recent": [], "known": []}

    def _write_registry(self, data: Mapping[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_name(f".library.json.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.registry_path)

    # ---------------------------------------------------------------- keys / paths
    def _check_key(self, key: Any) -> str:
        key = str(key or "")
        if not key or key != Path(key).name or key.startswith(".") or "/" in key or "\\" in key or "\0" in key:
            raise LibraryError(f"工程标识无效：{key!r}", 400)
        return key

    def _path(self, key: str) -> Path:
        key = self._check_key(key)
        path = (self.root / (key + SUFFIX)).resolve()
        if path.parent != self.root:
            raise LibraryError("工程标识无效", 400)
        return path

    def _archived_path(self, key: str) -> Path:
        key = self._check_key(key)
        path = (self.archive_root / (key + SUFFIX)).resolve()
        if path.parent != self.archive_root.resolve():
            raise LibraryError("工程标识无效", 400)
        return path

    def _unique_key(self, base: str) -> str:
        key, n = base, 2
        while (self.root / (key + SUFFIX)).exists():
            key = f"{base}-{n}"
            n += 1
        return key

    def _active_names(self, exclude_key: Optional[str] = None) -> Dict[str, str]:
        names: Dict[str, str] = {}
        if self.root.is_dir():
            for p in sorted(self.root.glob("*" + SUFFIX)):
                if p.stem == exclude_key or p.name.startswith("."):
                    continue
                names[inspect_project_file(p)["name"].casefold()] = p.stem
        return names

    # ---------------------------------------------------------------- listing
    def _entry(self, path: Path, key: str, *, archived: bool = False, external: bool = False,
               opened: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
        rec = inspect_project_file(path)
        rec.update(key=key, archived=archived, external=external,
                   last_opened_at=(opened or {}).get(str(path)))
        if archived:
            meta = path.with_suffix(".json")
            try:
                info = json.loads(meta.read_text(encoding="utf-8"))
                rec["archived_at"] = info.get("archived_at")
                rec["original_key"] = info.get("original_key")
            except (OSError, ValueError):
                rec["archived_at"] = rec["original_key"] = None
        return rec

    def _opened_map(self) -> Dict[str, str]:
        return {r.get("path"): r.get("opened_at") for r in self._read_registry().get("recent", []) if isinstance(r, dict)}

    def list(self, *, q: Optional[str] = None, sort: str = "updated", order: Optional[str] = None,
             archived: bool = False, extra: Sequence[Path | str] = ()) -> List[Dict[str, Any]]:
        """Projects of the library (or its archive), plus ``extra`` outside files (e.g. the one being served)."""
        if sort not in SORT_KEYS:
            raise LibraryError(f"排序键须为 {'/'.join(SORT_KEYS)}")
        if order not in (None, "asc", "desc"):
            raise LibraryError("order 须为 asc 或 desc")
        opened = self._opened_map()
        entries: List[Dict[str, Any]] = []
        folder = self.archive_root if archived else self.root
        if folder.is_dir():
            for p in sorted(folder.glob("*" + SUFFIX)):
                if not p.name.startswith(".") or archived:
                    entries.append(self._entry(p, p.stem, archived=archived, opened=opened))
        if not archived:
            seen = {Path(e["path"]) for e in entries}
            outside: List[Path] = []
            reg = self._read_registry()
            for r in reg.get("recent", []):
                if isinstance(r, dict) and r.get("path"):
                    outside.append(Path(r["path"]))
            outside += [Path(k) for k in reg.get("known", []) if isinstance(k, str)]
            outside += [Path(p).expanduser().resolve() for p in extra]
            for p in outside:
                if p in seen or not p.is_file() or p.parent == self.root:
                    continue
                seen.add(p)
                entries.append(self._entry(p, _external_key(p), external=True, opened=opened))
        if q:
            needle = q.strip().casefold()
            entries = [e for e in entries if needle in " ".join(str(e.get(k) or "") for k in ("name", "key", "crs", "description", "path")).casefold()]
        sentinel = "" if sort in ("name", "crs", "created", "updated", "opened") else -1
        field = {"name": "name", "created": "created_at", "updated": "updated_at", "crs": "crs", "points": "n_points",
                 "observations": "n_observations", "opened": "last_opened_at"}[sort]

        def keyf(e: Mapping[str, Any]):
            v = e.get(field)
            if v is None:
                v = sentinel
            return v.casefold() if isinstance(v, str) else v

        default_order = "asc" if sort in ("name", "crs") else "desc"
        entries.sort(key=lambda e: (keyf(e), str(e.get("name") or "").casefold()), reverse=(order or default_order) == "desc")
        return entries

    def get(self, key: str, *, extra: Sequence[Path | str] = ()) -> Dict[str, Any]:
        for e in self.list(extra=extra):
            if e["key"] == key:
                return e
        if self._archived_path(key).is_file():
            return self._entry(self._archived_path(key), key, archived=True)
        raise LibraryError(f"没有工程 {key!r}", 404)

    def resolve(self, key: str, *, extra: Sequence[Path | str] = ()) -> Path:
        """File path of an active project (library or registered outside file)."""
        key = self._check_key(key)
        path = self._path(key)
        if path.is_file():
            return path
        reg = self._read_registry()
        for cand in [r.get("path") for r in reg.get("recent", []) if isinstance(r, dict)] + list(reg.get("known", [])):
            if isinstance(cand, str) and cand and _external_key(Path(cand)) == key and Path(cand).is_file():
                return Path(cand)
        for p in extra:
            p = Path(p).expanduser().resolve()
            if _external_key(p) == key and p.is_file():
                return p
        raise LibraryError(f"没有工程 {key!r}", 404)

    def recent(self, limit: int = 10, *, extra: Sequence[Path | str] = ()) -> List[Dict[str, Any]]:
        out = []
        for r in self._read_registry().get("recent", []):
            if len(out) >= limit:
                break
            if not isinstance(r, dict) or not r.get("path"):
                continue
            p = Path(r["path"])
            if not p.is_file():
                continue
            ext = p.parent != self.root
            out.append(self._entry(p, _external_key(p) if ext else p.stem, external=ext, opened={str(p): r.get("opened_at")}))
        return out

    # ---------------------------------------------------------------- mutations
    def record_open(self, path: Path | str) -> None:
        path = Path(path).expanduser().resolve()
        with _flock(self.lock_path):
            reg = self._read_registry()
            recent = [r for r in reg["recent"] if isinstance(r, dict) and r.get("path") != str(path)]
            recent.insert(0, {"path": str(path), "opened_at": datetime.now(timezone.utc).isoformat(timespec="microseconds")})
            reg["recent"] = recent[:MAX_RECENT]
            self._write_registry(reg)

    def remember(self, path: Path | str) -> None:
        """Register an outside project file (e.g. the one first served) so it stays listed after another one is opened."""
        path = Path(path).expanduser().resolve()
        if path.parent == self.root or not path.is_file():
            return
        with _flock(self.lock_path):
            reg = self._read_registry()
            if str(path) not in reg["known"]:
                reg["known"] = (reg["known"] + [str(path)])[-50:]
                self._write_registry(reg)

    def _forget(self, path: Path) -> None:
        reg = self._read_registry()
        before = (len(reg["recent"]), len(reg["known"]))
        reg["recent"] = [r for r in reg["recent"] if not (isinstance(r, dict) and r.get("path") == str(path))]
        reg["known"] = [k for k in reg["known"] if k != str(path)]
        if (len(reg["recent"]), len(reg["known"])) != before:
            self._write_registry(reg)

    def create(self, name: Any, *, crs: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
        from .store import save_project
        name = _clean_name(name)
        with _flock(self.lock_path):
            if name.casefold() in self._active_names():
                raise LibraryError(f"已有同名工程 {name!r}", 409)
            key = self._unique_key(_slug(name))
            path = self.root / (key + SUFFIX)
            project: Dict[str, Any] = {"name": name, "points": [], "crs": (str(crs).strip() or None) if crs else None}
            if description:
                project["description"] = str(description)[:2000]
            try:
                save_project(path, project)
            except BaseException:
                for suf in ("", "-wal", "-shm"):
                    try:
                        os.unlink(str(path) + suf)
                    except OSError:
                        pass
                raise
        return self.get(key)

    def copy(self, key: str, name: Any, *, extra: Sequence[Path | str] = ()) -> Dict[str, Any]:
        """Consistent copy (SQLite online backup) of an active project into the library under a new name."""
        name = _clean_name(name)
        src = self.resolve(key, extra=extra)
        with _flock(self.lock_path):
            if name.casefold() in self._active_names():
                raise LibraryError(f"已有同名工程 {name!r}", 409)
            new_key = self._unique_key(_slug(name))
            dest = self.root / (new_key + SUFFIX)
            tmp = self.root / f".copy-{os.getpid()}-{new_key}.tmp"
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=BUSY_SECONDS)
                d = sqlite3.connect(str(tmp))
                try:
                    s.backup(d)
                finally:
                    s.close()
                    d.close()
                self._set_display_name(tmp, name, copied_from=src.stem)
                os.replace(tmp, dest)
            finally:
                for suf in ("", "-wal", "-shm"):
                    try:
                        os.unlink(str(tmp) + suf)
                    except OSError:
                        pass
        return self.get(new_key)

    def _set_display_name(self, path: Path, name: str, *, copied_from: Optional[str] = None) -> None:
        """Rename the first project row through the store connection (its audit triggers record the change)."""
        from .store import _write_transaction, connect
        try:
            conn = connect(path)
        except (sqlite3.Error, ValueError) as exc:
            raise LibraryError(f"不是可写的 CtrlNet 工程文件：{exc}", 409)
        try:
            with _write_transaction(conn):
                row = conn.execute("SELECT id, metadata_json FROM projects ORDER BY created_at, id LIMIT 1").fetchone()
                if row is None:
                    raise LibraryError("工程文件里没有工程记录，不能改名")
                try:
                    meta = json.loads(row["metadata_json"] or "{}")
                except ValueError:
                    meta = {}
                if copied_from:
                    meta["copied_from"] = copied_from
                conn.execute("UPDATE projects SET name=?, metadata_json=?, updated_at=? WHERE id=?",
                             (name, json.dumps(meta, ensure_ascii=False), _now(), row["id"]))
        except sqlite3.Error as exc:
            raise LibraryError(f"写入失败：{exc}", 409)
        finally:
            conn.close()

    def rename(self, key: str, name: Any, *, extra: Sequence[Path | str] = ()) -> Dict[str, Any]:
        """Change the project's display name (the file name and the key stay)."""
        name = _clean_name(name)
        path = self.resolve(key, extra=extra)
        with _flock(self.lock_path):
            taken = self._active_names(exclude_key=path.stem if path.parent == self.root else None)
            if name.casefold() in taken:
                raise LibraryError(f"已有同名工程 {name!r}", 409)
            self._set_display_name(path, name)
        return self.get(key, extra=extra)

    def _exclusive(self, path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(str(path), timeout=BUSY_SECONDS, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout = %d" % int(BUSY_SECONDS * 1000))
            conn.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            conn.close()
            raise LibraryError("工程正在被使用（有别的连接在写），请先关闭后再试", 409) from exc
        return conn

    def archive(self, key: str, *, confirm: bool = False, in_use: Sequence[Path | str] = ()) -> Dict[str, Any]:
        """Move a library project to ``.archive`` (recoverable). Needs ``confirm=True``."""
        if confirm is not True:
            raise LibraryError("归档需要确认（confirm=true）", 400)
        path = self._path(key)
        if not path.is_file():
            if self.resolve(key, extra=()).is_file():
                raise LibraryError("库外的工程文件只登记不移动；先复制到工程库再归档", 400)
            raise LibraryError(f"没有工程 {key!r}", 404)
        if any(Path(p).expanduser().resolve() == path for p in in_use):
            raise LibraryError("这个工程正在被当前页面使用，先切换到别的工程再归档", 409)
        with _flock(self.lock_path):
            info = inspect_project_file(path)
            conn = self._exclusive(path)
            try:
                conn.execute("COMMIT")
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
            finally:
                conn.close()
            self.archive_root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            akey = f"{path.stem}--{stamp}"
            n = 2
            while self._archived_path(akey).exists():
                akey = f"{path.stem}--{stamp}-{n}"
                n += 1
            dest = self._archived_path(akey)
            os.replace(path, dest)
            for suf in ("-wal", "-shm"):
                try:
                    os.unlink(str(path) + suf)
                except OSError:
                    pass
            dest.with_suffix(".json").write_text(json.dumps(
                {"original_key": path.stem, "name": info.get("name"), "archived_at": _now()}, ensure_ascii=False), encoding="utf-8")
            self._forget(path)
        return self.get(akey)

    def restore(self, archived_key: str) -> Dict[str, Any]:
        src = self._archived_path(archived_key)
        if not src.is_file():
            raise LibraryError(f"归档里没有 {archived_key!r}", 404)
        with _flock(self.lock_path):
            meta = {}
            try:
                meta = json.loads(src.with_suffix(".json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            name = inspect_project_file(src)["name"]
            if name.casefold() in self._active_names():
                raise LibraryError(f"工程库里已有同名工程 {name!r}；先重命名或归档那一个", 409)
            base = _slug(str(meta.get("original_key") or archived_key.split("--")[0]))
            key = self._unique_key(base)
            os.replace(src, self.root / (key + SUFFIX))
            # the archived file was checkpointed when archived, so sidecars left by read-only listings are empty
            for leftover in (src.with_suffix(".json"), Path(str(src) + "-wal"), Path(str(src) + "-shm")):
                try:
                    os.unlink(leftover)
                except OSError:
                    pass
        return self.get(key)

    def purge(self, archived_key: str, *, confirm_name: Any = None) -> Dict[str, Any]:
        """Permanently delete an *archived* project; ``confirm_name`` must equal its name exactly."""
        src = self._archived_path(archived_key)
        if not src.is_file():
            if self._path(archived_key).is_file():
                raise LibraryError("只能永久删除已归档的工程：先归档", 400)
            raise LibraryError(f"归档里没有 {archived_key!r}", 404)
        name = inspect_project_file(src)["name"]
        if confirm_name != name:
            raise LibraryError("永久删除需要逐字输入工程名确认（confirm_name）", 400)
        with _flock(self.lock_path):
            for suf in ("", "-wal", "-shm"):
                try:
                    os.unlink(str(src) + suf)
                except FileNotFoundError:
                    pass
            try:
                os.unlink(src.with_suffix(".json"))
            except OSError:
                pass
        return {"purged": archived_key, "name": name}
