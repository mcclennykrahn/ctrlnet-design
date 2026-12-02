"""中性编辑器（``/editor``）的挂载点：不依赖论文专用代码，``--no-thesis`` 下同样可用。

草稿服务惰性创建：只有第一次访问 ``/api/editor/*`` 时才会创建/读取编辑器 SQLite，因此启动应用、
打开仪表盘都不会在磁盘上留下文件，也不会预设任何点位。共享工程（命名工程、方案谱系、合并、平差、
比较）放在 ``/api/editor/engineering/*``，与论文模式的 ``/api/engineering/*`` 互不干扰。
"""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Optional

from fastapi import FastAPI

from .editor_service import EditorService
from .editor_web import create_editor_router
from .project_bridge import create_bridge_router


def default_editor_db(project_path: Optional[Path | str] = None) -> Path:
    """编辑器 SQLite 默认位置：``CTRLNET_EDITOR_DB``，否则用户数据目录下按工程区分的文件。"""
    env = os.environ.get("CTRLNET_EDITOR_DB")
    if env:
        return Path(env).expanduser().resolve()
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "ctrlnet"
    key = str(Path(project_path).expanduser().resolve()) if project_path else "default"
    stem = Path(key).stem or "project"
    return base / f"editor-{stem}-{hashlib.sha1(key.encode('utf-8')).hexdigest()[:8]}.sqlite"


class LazyEditorService:
    """首次真正使用时才创建 :class:`EditorService`；``path`` 不触碰磁盘。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path).expanduser().resolve()
        self._service: Optional[EditorService] = None
        self._guard = threading.Lock()

    @property
    def created(self) -> bool:
        return self._service is not None

    def _get(self) -> EditorService:
        if self._service is None:
            with self._guard:
                if self._service is None:
                    self._service = EditorService(self.path)
        return self._service

    def __getattr__(self, name: str):
        if name.startswith("__") or name in ("_service", "_guard", "path"):
            raise AttributeError(name)
        return getattr(self._get(), name)


def mount_editor(app: FastAPI, editor_db: Optional[Path | str] = None, project_path: Optional[Path | str] = None) -> LazyEditorService:
    path = Path(editor_db).expanduser().resolve() if editor_db else default_editor_db(project_path)
    lazy = LazyEditorService(path)
    app.state.editor = lazy
    app.include_router(create_bridge_router(lazy, prefix="/api/editor/engineering", path=lazy.path))
    app.include_router(create_editor_router(lazy, neutral_options=True))
    return lazy
