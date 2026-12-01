"""``ctrlnet gridshift``: NTv2 / GeoTIFF horizontal grid shifts (inspect, apply to points, store in a project,
transform a project)."""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from .gridshift import FORMATS, GridShiftError


def _read_points(path: Path) -> List[dict]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        rows = data.get("points", data) if isinstance(data, dict) else data
        out = []
        for i, r in enumerate(rows, start=1):
            if isinstance(r, dict):
                out.append({"name": str(r.get("name", i)), "lat": float(r["lat"]), "lon": float(r["lon"])})
            else:
                out.append({"name": str(i), "lat": float(r[0]), "lon": float(r[1])})
        return out
    reader = csv.DictReader(io.StringIO(text))
    out = []
    for i, r in enumerate(reader, start=1):
        low = {k.strip().lower(): v for k, v in r.items() if k}
        out.append({"name": low.get("name") or str(i), "lat": float(low["lat"]), "lon": float(low["lon"])})
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="ctrlnet gridshift",
                                description="水平格网改正（NTv2 .gsb / PROJ GeoTIFF 水平偏移格网，含子格网），算法与 PROJ hgridshift 一致")
    p.add_argument("action", choices=("info", "apply", "import", "show", "clear", "project"))
    p.add_argument("target", type=Path, help="info/apply：格网文件；import/show/clear/project：工程文件")
    p.add_argument("grid", nargs="?", type=Path, help="import：格网文件；project：可选，不用工程中已导入的格网")
    p.add_argument("--format", choices=("auto",) + FORMATS, default="auto")
    p.add_argument("--points", type=Path, help="apply：点文件（CSV 列 name,lat,lon 或 JSON）")
    p.add_argument("--at", nargs=2, type=float, metavar=("LAT", "LON"), help="apply：单点（度）")
    p.add_argument("--inverse", action="store_true", help="反算（目标基准 → 源基准，迭代）")
    p.add_argument("--margin", type=float, default=0.1, help="import：裁剪边距（度，默认 0.1）")
    p.add_argument("--target-crs", help="project：目标 CRS（如 EPSG:25832）")
    p.add_argument("--out", type=Path, help="project：写出的新工程文件")
    p.add_argument("--dry-run", action="store_true", help="project：只试算")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--rows", action="store_true", help="project：输出逐点结果")
    a = p.parse_args(argv)
    from .gridshift import (clear_project_grid, import_project_grid, project_grid, read_grid,
                            transform_project_grid)
    try:
        if a.action in ("info", "apply"):
            gs = read_grid(a.target, a.format)
            if a.action == "info":
                print(json.dumps(gs.describe(), ensure_ascii=False, indent=2))
                return 0
            if a.at:
                pts = [{"name": "1", "lat": a.at[0], "lon": a.at[1]}]
            elif a.points:
                pts = _read_points(a.points)
            else:
                p.error("apply 需要 --points 或 --at")
            out = []
            for q in pts:
                try:
                    out.append(dict(q, **gs.apply_detail(q["lat"], q["lon"], inverse=a.inverse)) | {"lat_in": q["lat"], "lon_in": q["lon"]})
                except GridShiftError as exc:
                    out.append(dict(q, error=str(exc)))
            print(json.dumps({"grid": gs.name, "direction": "inverse" if a.inverse else "forward", "points": out},
                             ensure_ascii=False, indent=2))
            return 0 if all("error" not in r for r in out) else 2
        if not a.target.is_file():
            p.error(f"工程文件不存在：{a.target}")
        if a.action == "import":
            if a.grid is None:
                p.error("import 需要格网文件")
            print(json.dumps({"stored": import_project_grid(a.target, a.grid, fmt=a.format, margin_deg=a.margin)},
                             ensure_ascii=False, indent=2))
            return 0
        if a.action == "clear":
            clear_project_grid(a.target)
            print("已清除工程中的水平格网")
            return 0
        if a.action == "show":
            gs = project_grid(a.target)
            if gs is None:
                print("工程中没有导入水平格网")
                return 1
            print(json.dumps(gs.describe(), ensure_ascii=False, indent=2))
            return 0
        gs = read_grid(a.grid, a.format) if a.grid else None
        if not a.dry_run and a.out is None:
            p.error("project 需要 --out（或 --dry-run）")
        s = transform_project_grid(a.target, gs, inverse=a.inverse, target_crs=a.target_crs, out_path=a.out,
                                   dry_run=a.dry_run, overwrite=a.overwrite)
        if not a.rows:
            s = {k: v for k, v in s.items() if k != "rows"}
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    except GridShiftError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
