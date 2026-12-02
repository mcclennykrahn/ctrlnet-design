"""``/thesis`` 论文模式的挂载点：论文专用服务、页面与共享工程桥接只在这里接入应用。

产品主应用（:mod:`ctrlnet.webmap.app`）不导入 :class:`ThesisService` 等论文专用代码；
只有 ``create_app(..., thesis=True)``（默认，保持原有 ``/thesis`` 页面与 ``/api/thesis``、
``/api/engineering`` 行为）时才会懒加载本模块。``thesis=False`` 时应用不创建、不读写论文 SQLite，
也不预设任何论文数据。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI

from .project_bridge import create_bridge_router
from .thesis_web import ThesisService, create_thesis_router


def mount_thesis(app: FastAPI, thesis_db: Optional[Path | str] = None) -> ThesisService:
    """创建论文服务（初始为空工程），挂载桥接与 /thesis 路由，并登记到 ``app.state.thesis``。"""
    service = ThesisService(thesis_db)
    app.state.thesis = service
    app.include_router(create_bridge_router(service))
    app.include_router(create_thesis_router(service))
    return service
