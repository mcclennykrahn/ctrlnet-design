"""``ctrlnet basemap``: project imagery sources (user XYZ templates and WMTS) from the command line.

Sources are stored in the project file (``projects.metadata.tile_sources``) without any key value; a key is only
ever read from the environment variable named by ``--key-env`` (never from the command line, so it does not show
up in the process list, shell history, logs, reports or exports).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import tilesource as ts


class CliError(Exception):
    """A usage / state problem: printed to stderr, exit status 1."""


def _load(project: str) -> Dict[str, Any]:
    from .store import load_project
    if not Path(project).exists():
        raise CliError(f"工程文件不存在：{project}")
    return load_project(project)


def _save(project: str, sources: List[Dict[str, Any]]) -> None:
    from .store import update_project_metadata
    update_project_metadata(project, {"tile_sources": sources or None})


def _flags(a: argparse.Namespace) -> Dict[str, Any]:
    out: Dict[str, Any] = {"allow_cache": a.allow_cache, "allow_offline_export": a.allow_export, "allow_report": not a.no_report,
                           "allow_private_network": a.allow_private_network}
    for k_attr, k in (("terms_url", "terms_url"), ("timeout", "timeout_s"), ("min_zoom", "minZoom"), ("max_zoom", "maxZoom"),
                      ("licence_note", "licence_note"), ("short_label", "short_label")):
        v = getattr(a, k_attr, None)
        if v is not None:
            out[k] = v
    return out


def _common(p: argparse.ArgumentParser, wmts: bool = False) -> None:
    p.add_argument("--project", required=True, help="工程文件（.sqlite）")
    p.add_argument("--id", required=True, help="来源 id（小写字母/数字/-/_，不得与内置 satellite、road 等重名）")
    p.add_argument("--label", required=True)
    p.add_argument("--attribution", required=wmts is False, default=None, help="版权/署名（必填；WMTS 缺省时用服务提供者名）")
    p.add_argument("--terms-url")
    p.add_argument("--licence-note")
    p.add_argument("--short-label")
    p.add_argument("--min-zoom", type=int)
    p.add_argument("--max-zoom", type=int)
    p.add_argument("--timeout", type=float, help="每次请求超时秒数（1–60，默认 10）")
    p.add_argument("--key-param", help="密钥的 URL 参数名（如 tk）")
    p.add_argument("--key-env", help="保存密钥的环境变量名；密钥值只从这里读，不接受命令行参数")
    p.add_argument("--allow-cache", action="store_true", help="来源条款允许时才开：把取过的瓦片缓存到磁盘")
    p.add_argument("--allow-export", action="store_true", help="来源条款允许时才开：允许导出离线 MBTiles")
    p.add_argument("--no-report", action="store_true", help="不允许用作报告底图")
    p.add_argument("--allow-private-network", action="store_true", help="允许访问本机/内网地址（默认拒绝，防 SSRF）")
    p.add_argument("--replace", action="store_true", help="覆盖同 id 的来源")


def _store(project: str, clean: Dict[str, Any], replace: bool, has_env: bool, secret: Optional[str]) -> None:
    proj = _load(project)
    sources = ts.project_sources(proj)
    idx = next((i for i, s in enumerate(sources) if s["id"] == clean["id"]), None)
    if idx is None and len(sources) >= ts.MAX_SOURCES:
        raise CliError(f"每个工程最多 {ts.MAX_SOURCES} 个自定义来源")
    if idx is not None and not replace:
        raise CliError(f"已有同名来源 {clean['id']!r}（加 --replace 覆盖）")
    if secret and not has_env:
        raise CliError("URL 里带有密钥，但密钥不会写入工程文件，而命令行进程结束后也没有地方保存它：\n"
                         "请改用 --key-param NAME --key-env ENVVAR，并在环境变量里提供密钥值（URL 里去掉密钥）。")
    if idx is None:
        sources.append(clean)
    else:
        sources[idx] = clean
    _save(project, sources)
    msg = f"[ok] 已保存来源 {clean['id']}（{clean['type']}，{clean['crs']}，缩放 {clean['minZoom']}–{clean['maxZoom']}）"
    print(msg)
    if ts.needs_key(clean):
        env = (clean.get("key") or {}).get("env")
        print(f"[提示] 该来源需要密钥：{'设置环境变量 ' + env if env else '启动网页后在底图来源面板输入（只放服务端内存）'}；密钥不会写入工程、报告或导出。")


def _caps_args(url: str, a: argparse.Namespace) -> Dict[str, Any]:
    value = os.environ.get(a.key_env) if getattr(a, "key_env", None) else None
    if getattr(a, "key_env", None) and not value:
        print(f"[提示] 环境变量 {a.key_env} 为空：以无密钥请求。", file=sys.stderr)
    return {"key_param": a.key_param if value else None, "key_value": value, "allow_private": a.allow_private_network,
            "timeout": float(a.timeout or 15.0)}


def _print_caps(summary: Dict[str, Any]) -> None:
    print(f"服务：{summary.get('title') or '—'}；提供者：{summary.get('provider') or '—'}；WMTS {summary.get('version') or ''}；GetTile 编码：{','.join(summary.get('encodings') or []) or '—'}")
    if summary.get("fees") or summary.get("access_constraints"):
        print(f"费用：{summary.get('fees') or '—'}；使用限制：{summary.get('access_constraints') or '—'}（请核对后再填署名/授权标志）")
    print("\n矩阵集：")
    for name, t in summary["tile_matrix_sets"].items():
        print(f"  {'✓' if t['supported'] else '✗'} {name:<14} {t.get('crs') or t.get('supported_crs'):<22} {t['n_levels']:>2} 级  {t['reason']}")
    print("\n图层：")
    for lay in summary["layers"]:
        sets = ", ".join(lay["tile_matrix_sets"])
        styles = ", ".join(s["id"] + ("*" if s.get("default") else "") for s in lay["styles"]) or "—"
        print(f"  {lay['identifier']:<24} {lay.get('title') or '':<24} 格式 {','.join(lay['formats']) or '—'}；样式 {styles}；矩阵集 {sets}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="ctrlnet basemap", description="项目影像底图来源：用户 XYZ 模板与 WMTS（KVP / RESTful）。密钥只经环境变量，不写入工程、报告、日志或导出。")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="列出工程里的来源")
    p.add_argument("--project", required=True)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("caps", help="读取 WMTS GetCapabilities：图层/样式/矩阵集/格式，并判定哪些矩阵集可用")
    p.add_argument("--url", required=True)
    p.add_argument("--key-param")
    p.add_argument("--key-env")
    p.add_argument("--allow-private-network", action="store_true")
    p.add_argument("--timeout", type=float)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("add-xyz", help="添加 XYZ 模板（{z}/{x}/{y} 或 {-y}，可用 {s} + --subdomains）")
    _common(p)
    p.add_argument("--url", required=True)
    p.add_argument("--tile-size", type=int, choices=(256, 512), default=256)
    p.add_argument("--tiling", choices=("mercator", "geographic"), default="mercator", help="geographic = 2:1 经纬度金字塔（CGCS2000/WGS84，天地图 c 风格），服务端重采样为墨卡托")
    p.add_argument("--subdomains")
    p.add_argument("--zoom-offset", type=int, default=0)
    p = sub.add_parser("add-wmts", help="按 GetCapabilities 选图层/样式/矩阵集添加 WMTS 来源")
    _common(p, wmts=True)
    p.add_argument("--url", required=True, help="Capabilities 地址（可不含 REQUEST 参数）")
    p.add_argument("--layer", required=True)
    p.add_argument("--style")
    p.add_argument("--tile-matrix-set")
    p.add_argument("--format")
    p.add_argument("--mode", choices=("kvp", "rest"))
    p.add_argument("--endpoint", help="覆盖 GetTile 端点（Capabilities 里给的是内网地址时）")
    p = sub.add_parser("remove", help="删除来源")
    p.add_argument("--project", required=True)
    p.add_argument("id")
    p = sub.add_parser("probe", help="取一块试验瓦片，报告成功或归因后的失败原因")
    p.add_argument("--project", required=True)
    p.add_argument("id")
    p.add_argument("--lon", type=float, default=117.2)
    p.add_argument("--lat", type=float, default=34.2)
    p.add_argument("--z", type=int)
    p = sub.add_parser("export-mbtiles", help="导出一小块离线 MBTiles（来源须 allow_offline_export；硬上限 10000 块）")
    p.add_argument("--project", required=True)
    p.add_argument("id")
    p.add_argument("--bounds", type=float, nargs=4, required=True, metavar=("W", "S", "E", "N"))
    p.add_argument("--zooms", required=True, help="如 14,15,16")
    p.add_argument("--out", required=True)
    p.add_argument("--max-tiles", type=int, default=500)
    p.add_argument("--delay", type=float, default=0.15, help="每块之间的间隔秒数（礼貌限速）")
    p = sub.add_parser("cache", help="磁盘瓦片缓存统计 / 清空")
    p.add_argument("--project", required=True)
    p.add_argument("action", choices=("stats", "clear"))
    a = parser.parse_args(argv)

    try:
        return _run(a)
    except (ts.TileSourceError, CliError) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


def _run(a: argparse.Namespace) -> int:
    if a.cmd == "caps":
        caps = ts.fetch_capabilities(a.url, **_caps_args(a.url, a))
        summary = ts.capabilities_summary(caps)
        if a.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            _print_caps(summary)
        return 0
    if a.cmd == "list":
        sources = ts.project_sources(_load(a.project))
        if a.json:
            print(json.dumps([{**s, "key_state": ts.key_state(s)} for s in sources], ensure_ascii=False, indent=2))
            return 0
        if not sources:
            print("（工程里没有自定义影像来源；内置 satellite = Esri、road = OSM 仍可用）")
        for s in sources:
            w = s.get("wmts") or {}
            kind = f"WMTS {w.get('layer')}/{w.get('tile_matrix_set')}/{w.get('mode')}" if w else f"XYZ {s.get('tileSize', 256)}px/{s.get('tiling')}"
            print(f"{s['id']:<16} {kind:<36} {s['crs']:<10} z{s['minZoom']}–{s['maxZoom']:<3} 密钥:{ts.key_state(s):<7} "
                  f"缓存:{'允许' if s.get('allow_cache') else '否'} 导出:{'允许' if s.get('allow_offline_export') else '否'} "
                  f"报告:{'可' if s.get('allow_report', True) else '否'}  {s['label']}  {s['attribution'][:60]}")
        return 0
    if a.cmd == "add-xyz":
        raw: Dict[str, Any] = {"id": a.id, "type": "xyz", "label": a.label, "attribution": a.attribution, "url": a.url, "tileSize": a.tile_size,
                               "tiling": a.tiling, "zoom_offset": a.zoom_offset, **_flags(a)}
        if a.subdomains:
            raw["subdomains"] = a.subdomains
        key = {k: v for k, v in (("param", a.key_param), ("env", a.key_env)) if v}
        if key:
            raw["key"] = key
        clean, secret = ts.normalize_source(raw)
        _store(a.project, clean, a.replace, bool(a.key_env), secret)
        return 0
    if a.cmd == "add-wmts":
        caps = ts.fetch_capabilities(a.url, **_caps_args(a.url, a))
        flags = _flags(a)
        clean, secret = ts.source_from_capabilities(caps, layer=a.layer, id=a.id, label=a.label, attribution=a.attribution, style=a.style,
                                                    tile_matrix_set=a.tile_matrix_set, format=a.format, mode=a.mode, key_param=a.key_param,
                                                    key_env=a.key_env, endpoint=a.endpoint, **flags)
        _store(a.project, clean, a.replace, bool(a.key_env), secret)
        return 0
    if a.cmd == "remove":
        sources = ts.project_sources(_load(a.project))
        kept = [s for s in sources if s["id"] != a.id]
        if len(kept) == len(sources):
            print(f"[error] 工程里没有来源 {a.id!r}", file=sys.stderr)
            return 1
        _save(a.project, kept)
        print(f"[ok] 已删除 {a.id}")
        return 0
    proj = _load(a.project)
    pid = f"{Path(a.project).stem}-{proj.get('id') or 'p'}"
    if a.cmd == "cache":
        cache = ts.TileCache(ts.default_cache_path(pid))
        if a.action == "stats":
            print(json.dumps(cache.stats(), ensure_ascii=False))
        else:
            print(f"[ok] 已清除 {cache.clear()} 块缓存")
        return 0
    src = ts.resolve_source(proj, a.id)
    cache = ts.TileCache(ts.default_cache_path(pid)) if src.get("allow_cache") else None
    if a.cmd == "probe":
        r = ts.probe(src, lon=a.lon, lat=a.lat, z=a.z, cache=cache)
        if r["ok"]:
            print(f"[ok] {a.id}：z{r['z']} 一块 {r['bytes']} 字节（{r['content_type']}，{r['ms']} ms）")
            return 0
        print(f"[失败] {a.id}：{r['failure']['message']}（{r['failure']['code']}）", file=sys.stderr)
        return 1
    if a.cmd == "export-mbtiles":
        zooms = [int(v) for v in a.zooms.split(",") if v.strip()]
        done: Dict[str, int] = {}

        def prog(i: int, n: int) -> None:
            if i == n or i % 50 == 0:
                print(f"  {i}/{n}", file=sys.stderr)
            done["n"] = i
        st = ts.export_mbtiles(src, a.bounds, zooms, a.out, max_tiles=a.max_tiles, delay_s=a.delay, cache=cache, progress=prog)
        print(f"[ok] {a.out}：{st['tiles']} 块（失败 {st['failed']}），{st['bytes']} 字节；署名已写入 metadata：{src['attribution']}")
        print("[提示] 仅用于来源条款允许的离线副本；元数据里没有上游地址与密钥。")
        return 0
    return 2


if __name__ == "__main__":
    raise CliError(main())
