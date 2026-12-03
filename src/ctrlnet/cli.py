"""Installed CLI; optional features are imported only after argument parsing."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def adjust_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet adjust", description="计算 SQLite 工程方案并缓存结果")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--scenario")
    parser.add_argument("--out", type=Path, help="JSON 输出路径；默认标准输出")
    parser.add_argument("--force", action="store_true", help="重新计算缓存")
    parser.add_argument("--measured", action="store_true", help="用观测值做实测平差 + 整体检验 + 粗差探测（默认为设计精度）")
    parser.add_argument("--test", choices=("w", "tau"), default="w", help="粗差探测统计量：Baarda w（默认）或 Pope τ")
    parser.add_argument("--max-remove", type=int, default=None, metavar="N",
                        help="每个分网的自动粗差剔除上限；0 仅检验、不自动剔除（联合模式对全网；不限制可选稳健重加权）")
    parser.add_argument("--alpha", type=float, default=0.001, help="粗差探测显著性（默认 0.001，|w|>3.29）")
    parser.add_argument("--global-alpha", type=float, default=None, metavar="A",
                        help="整体 χ² 检验显著性（默认 0.05）；与 --alpha（粗差探测）分开")
    parser.add_argument("--reliability-alpha", type=float, default=None, metavar="A0",
                        help="实测可靠性 α0（双侧，默认 0.001，Baarda 1968）；与 --alpha（粗差探测）分开")
    parser.add_argument("--reliability-power", type=float, default=None, metavar="P",
                        help="实测可靠性检验功效（默认 0.80，Baarda 1968）；设计阶段不受此选项影响")
    parser.add_argument("--joint-snooping", choices=("chi2", "f"), default=None,
                        help="整条基线联合探测（仅 GNSS 三维基线，默认关＝分量 Baarda w）：chi2（T_q，σ0 已知，Teunissen 2024）或 f（Studentized F，σ0 未知，Kok 1984）；逐轮剔除 p 值最小者")
    parser.add_argument("--repeats", choices=("individual", "mean"), default=None,
                        help="往返 / 对向 / 重复观测的处理（默认不处理，结果与以前完全相同）：individual 逐条入平差，mean 取均值后入平差；"
                             "设置（观测族、相关系数、限差、三角高程精度）用 --repeats-config，见 docs/repeated_observations.md")
    parser.add_argument("--repeats-config", default=None, metavar="JSON|FILE",
                        help="repeats 设置：JSON 文本或文件，如 {\"correlation\":0.3,\"tolerance\":{\"leveling\":{\"grade\":\"4\"}}}；不预设限差")
    parser.add_argument("--robust", choices=("none", "huber", "igg3"), default="none",
                        help="附加稳健估计（等价权迭代重加权：IGG-III / Huber；平面、水准、GNSS 三维及联合平差均支持）")
    parser.add_argument("--robust-k0", type=float, default=None, metavar="K0",
                        help="IGG-III k0（默认 1.5；文献范围 1.0–1.5）")
    parser.add_argument("--robust-k1", type=float, default=None, metavar="K1",
                        help="IGG-III k1（默认 3.0；文献范围 2.5–8.0；其余取值为自定义）")
    parser.add_argument("--robust-c", type=float, default=None, metavar="C", help="Huber 常数 c（默认 1.345）")
    parser.add_argument("--robust-scale", choices=("prior", "mad"), default=None,
                        help="标准化残差尺度：prior（σ0 = 1，默认，与 Baarda 一致）或 mad（1.4826·MAD）；平面网默认也走同一选项")
    parser.add_argument("--robust-engine", choices=("irls", "legacy"), default=None,
                        help="平面网稳健引擎：irls（默认，精确残差协方差，与水准/GNSS/联合相同）或 legacy（原实现，便于复现旧工程）")
    parser.add_argument("--model", choices=("separate", "hybrid"), default="separate",
                        help="separate：各网型分别（默认）；hybrid：平面+水准+GNSS 三维联合（需 TM CRS）；不加 --measured 时为联合设计精度")
    parser.add_argument("--zeta", choices=("none", "given", "constant", "plane", "grid", "grid_offset"), default="none",
                        help="联合平差高程异常模型：none / given（点 zeta_m）/ constant / plane / grid（导入的格网，"
                             "见 ctrlnet geoid）/ grid_offset（格网 + 待估常数）")
    parser.add_argument("--leveling-datum", default=None, metavar="DATUM",
                        help="水准基准（分网水准与联合平差）：auto（默认：有 sigma_H 则加权，否则固定）/ fixed / weighted / free / quasi")
    parser.add_argument("--quasi-stable", default=None, metavar="NAMES",
                        help="拟稳点名，逗号分隔（与 --leveling-datum quasi 一起使用）")
    parser.add_argument("--vce", choices=("none", "helmert", "forstner"), default="none",
                        help="方差分量估计（仅 --measured --model hybrid）：helmert（严密公式）/ forstner（迭代比值式），"
                             "距离 / 角度 / 水准 / GNSS 基线各一组")
    parser.add_argument("--vce-reference", choices=("distance", "angle", "leveling", "gnss3d"), default=None,
                        help="基准组（因子固定为 1，其余为相对值；默认各组全估计）")
    parser.add_argument("--vce-min-redundancy", type=float, default=None, metavar="R",
                        help="组多余度小于 R 时不估计（默认 2；软件规则，可调）")
    parser.add_argument("--format", choices=("json", "md", "csv", "obs-csv", "ellipse-csv", "geojson", "dxf"), default="json",
                        help="输出格式（md/csv/obs-csv 仅用于 --measured；设计模式下 ellipse-csv/geojson/dxf 导出先验误差椭圆）")
    parser.add_argument("--tolerance", help="相对误差椭圆限差检核，如 20mm+50ppm（置信长半轴 ≤ c + ppm·D；设计模式按先验 χ² 椭圆）")
    parser.add_argument("--ellipse-confidence", default=None, metavar="P",
                        help="误差椭圆置信水平：90 / 95 / 99（或 0.9 / 0.95 / 0.99；默认 95）。实测按 F(α; k, dof)，设计先验按 χ²(α; k)")
    args = parser.parse_args(argv)
    if not args.project.is_file():
        parser.error(f"工程文件不存在：{args.project}")
    design_ell = not args.measured and args.format in ("ellipse-csv", "geojson", "dxf")
    if args.format not in ("json", "md" if args.model == "hybrid" else "json") and not args.measured and not design_ell:
        parser.error(f"--format {args.format} 需要 --measured（联合设计 --model hybrid 可用 json / md；"
                     "设计模式可用 ellipse-csv / geojson / dxf 导出先验椭圆）")
    from .ellipses import apply_result_ellipse_options, parse_confidence
    try:
        conf = parse_confidence(args.ellipse_confidence)
    except ValueError as exc:
        parser.error(str(exc))
    if args.tolerance and not args.measured:
        from .ellipses import parse_tolerance
        try:
            parse_tolerance(args.tolerance)
        except ValueError as exc:
            parser.error(str(exc))
    if args.vce != "none" and not (args.measured and args.model == "hybrid"):
        parser.error("--vce 只用于 --measured --model hybrid（联合平差）")
    if args.global_alpha is not None and not args.measured:
        parser.error("--global-alpha 需要 --measured")
    if args.max_remove is not None:
        if not args.measured:
            parser.error("--max-remove 需要 --measured")
        if args.max_remove < 0:
            parser.error("--max-remove 必须是非负整数")
    if (getattr(args, "reliability_alpha", None) is not None or getattr(args, "reliability_power", None) is not None) and not args.measured:
        parser.error("--reliability-alpha / --reliability-power 只用于 --measured（设计阶段默认不变）")
    if getattr(args, "joint_snooping", None) and not args.measured:
        parser.error("--joint-snooping 只用于 --measured")
    if (getattr(args, "repeats", None) or getattr(args, "repeats_config", None)) and not args.measured:
        parser.error("--repeats / --repeats-config 只用于 --measured")
    if args.measured:
        from .exceptions import AdjustmentError
        from .measured import MeasuredDataError, measured_report_markdown, run_measured_adjustment
        from .repeats import RepeatsError, settings_from_cli
        from .ellipses import parse_tolerance
        if not 0.0 < args.alpha < 0.5:
            parser.error("--alpha 必须在 (0, 0.5) 内")
        try:
            parse_tolerance(args.tolerance)
        except ValueError as exc:
            parser.error(str(exc))
        try:
            rp = {k: v for k, v in (("k0", args.robust_k0), ("k1", args.robust_k1), ("c", args.robust_c),
                                    ("scale", args.robust_scale), ("engine", args.robust_engine)) if v is not None}
            qs = [x.strip() for x in (args.quasi_stable or "").split(",") if x.strip()] or None
            result = run_measured_adjustment(args.project, args.scenario, test=args.test, alpha=args.alpha,
                                             global_alpha=0.05 if args.global_alpha is None else args.global_alpha,
                                             robust=args.robust, force=args.force, max_remove=args.max_remove, model=args.model, zeta=args.zeta,
                                             robust_params=rp or None,
                                             leveling_datum=args.leveling_datum, quasi_stable=qs,
                                             vce=args.vce, vce_params={k: v for k, v in (
                                                 ("reference", args.vce_reference),
                                                 ("min_redundancy", args.vce_min_redundancy)) if v is not None} or None,
                                             reliability_alpha=args.reliability_alpha,
                                             reliability_power=args.reliability_power,
                                             joint_snooping=args.joint_snooping,
                                             repeats=settings_from_cli(args.repeats, args.repeats_config))
        except (MeasuredDataError, RepeatsError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except AdjustmentError as exc:
            print(f"平差失败：{exc}", file=sys.stderr)
            return 2
        result = apply_result_ellipse_options(result, conf, args.tolerance)
        if args.format in ("csv", "obs-csv", "ellipse-csv", "geojson", "dxf"):
            from .fieldio import export_measured
            from .store import load_project, snapshot
            payload = snapshot(args.project, args.scenario)["payload"]
            content = export_measured(result, payload, args.format, crs=load_project(args.project).get("crs"))[0]
        elif args.format == "md":
            content = measured_report_markdown(result)
        else:
            content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    elif design_ell:  # a-priori (design) error ellipses: sigma0 = 1, chi-square factors
        from .ellipse_report import design_ellipses
        from .fieldio import export_design_ellipses
        from .measured import MeasuredDataError
        from .store import load_project, snapshot
        try:
            ell = design_ellipses(args.project, args.scenario, model=args.model, zeta=args.zeta,
                                  tolerance=args.tolerance, confidence=conf, force=args.force)
        except MeasuredDataError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        content = export_design_ellipses(ell, snapshot(args.project, args.scenario)["payload"], args.format,
                                         crs=load_project(args.project).get("crs"))[0]
    elif args.model == "hybrid":  # design (pre-analysis) of the combined system
        from .hybrid import hybrid_design_markdown
        from .measured import MeasuredDataError, run_hybrid_design
        try:
            result = run_hybrid_design(args.project, args.scenario, zeta=args.zeta, confidence=conf, force=args.force)
        except MeasuredDataError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if args.format == "md":
            content = "\n".join(["# 联合设计精度（平面 + 水准 + GNSS 三维）", ""] + hybrid_design_markdown(result)) + "\n"
        else:
            result = apply_result_ellipse_options(result, conf, args.tolerance)
            content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    else:
        from .store import get_or_compute_result
        opts = None if abs(conf - 0.95) < 1e-12 else {"confidence": conf}  # planar design precision follows the level
        result = apply_result_ellipse_options(get_or_compute_result(args.project, args.scenario, options=opts,
                                                                    force=args.force), conf, args.tolerance)
        content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(content, encoding="utf-8")
    else:
        print(content, end="")
    return 0


def _add_reduction_args(parser, *, flag: bool = True) -> None:
    group = parser.add_argument_group("观测归算至投影面（ctrlnet.reduction；需工程 CRS 为 UTM / CGCS2000 3° / MGA）")
    if flag:
        group.add_argument("--reduce", action="store_true",
                           help="导入时把斜距/平距归算到椭球面（或大地水准面）再乘线尺度比，方向/角度加 t−T 改正")
    group.add_argument("--surface", choices=("ellipsoid", "sealevel"), default="ellipsoid",
                       help="ellipsoid：用大地高 h（h_ell 或 H+zeta_m/--geoid-n）；sealevel：用高程 H")
    group.add_argument("--refraction-k", type=float, default=0.13, help="大气折光系数 k（天顶距算高差用，默认 0.13）")
    group.add_argument("--geoid-n", type=float, help="点无 zeta_m/h_ell 时使用的常数高程异常 N（m）")
    group.add_argument("--azimuth", choices=("skip", "geodetic"), default="skip",
                       help="方位角观测：skip（视为已是坐标方位角）或 geodetic（大地方位角 → 坐标弦方位角）")
    group.add_argument("--no-grid", action="store_true", help="只归算到椭球面/大地水准面，不乘投影线尺度比")
    group.add_argument("--no-arc-to-chord", action="store_true", help="不加方向弧弦改正 t−T")


def _reduction_options(args):
    return {"surface": args.surface, "refraction_k": args.refraction_k, "geoid_n_m": args.geoid_n,
            "azimuth": args.azimuth, "to_grid": not args.no_grid, "arc_to_chord": not args.no_arc_to_chord}


def reduce_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet reduce",
                                     description="把工程方案中尚未归算的外业观测归算至投影面（生成新方案版本；--dry-run 只预览）")
    parser.add_argument("project", type=Path)
    parser.add_argument("--scenario")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rows", action="store_true", help="输出逐条归算明细")
    _add_reduction_args(parser, flag=False)
    args = parser.parse_args(argv)
    if not args.project.is_file():
        parser.error(f"工程文件不存在：{args.project}")
    from .reduction import ReductionError, ReductionOptions, reduce_project_observations
    try:
        summary = reduce_project_observations(args.project, args.scenario, dry_run=args.dry_run,
                                              options=ReductionOptions.from_mapping(_reduction_options(args)))
    except (ReductionError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not args.rows:
        summary.pop("rows", None)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def import_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet import", description="导入外业观测（CSV / JSON / Leica GSI）到工程方案")
    parser.add_argument("file", type=Path, help="观测文件")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--scenario")
    parser.add_argument("--format", choices=("auto", "csv", "json", "gsi"), default="auto")
    parser.add_argument("--mode", choices=("merge", "replace"), default="merge",
                        help="merge：按 id 或端点匹配写入观测值并追加新观测；replace：整体替换方案观测")
    parser.add_argument("--a-mm", type=float, help="GSI 距离先验 a（mm）")
    parser.add_argument("--b-ppm", type=float, help="GSI 距离先验 b（ppm）")
    parser.add_argument("--sigma", type=float, help="GSI 方向先验 σ（″）")
    parser.add_argument("--session-covariance", action="store_true",
                        help="FILE 是同一时段基线的全协方差（JSON sessions 或 CSV 逐项），写入方案里已有的 GNSS 基线；见 docs/gnss_session_covariance.md")
    _add_reduction_args(parser)
    args = parser.parse_args(argv)
    if not args.project.is_file():
        parser.error(f"工程文件不存在：{args.project}")
    if not args.file.is_file():
        parser.error(f"观测文件不存在：{args.file}")
    if args.session_covariance:
        from .fieldio import FieldImportError, import_session_covariance
        try:
            summary = import_session_covariance(args.project, args.scenario, args.file.read_text(encoding="utf-8-sig"),
                                                "auto" if args.format == "auto" else args.format)
        except (FieldImportError, KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    from .fieldio import FieldImportError, guess_format, import_observations
    fmt = guess_format(args.file.name) if args.format == "auto" else args.format
    options = {"a_mm": args.a_mm, "b_ppm": args.b_ppm, "sigma_arcsec": args.sigma} if fmt == "gsi" else {}
    try:
        summary = import_observations(args.project, args.scenario, args.file.read_text(encoding="utf-8-sig"), fmt,
                                      mode=args.mode, reduce=_reduction_options(args) if args.reduce else None,
                                      **options)
    except (FieldImportError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def new_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet new", description="由通用点文件 + 观测文件新建 SQLite 工程（任意点名、任意平面坐标系）")
    parser.add_argument("project", type=Path, help="要创建的 .sqlite 工程文件")
    parser.add_argument("--points", required=True, type=Path, help="点文件（CSV 表头 name,E,N[,H,fixed,sigma_E_mm,sigma_N_mm] 或 JSON）")
    parser.add_argument("--observations", type=Path, help="可选观测文件（CSV / JSON / GSI；无 value 的观测仅用于设计）")
    parser.add_argument("--points-format", choices=("auto", "csv", "json"), default="auto")
    parser.add_argument("--format", choices=("auto", "csv", "json", "gsi"), default="auto", help="观测文件格式")
    parser.add_argument("--name", default=None, help="工程名（默认取文件名）")
    parser.add_argument("--crs", default=None, help="平面坐标系标识，如 EPSG:4547、EPSG:32650 或 LOCAL；仅记录，不做转换")
    parser.add_argument("--unit", choices=("m", "ft", "usft"), default="m", help="点坐标单位（换算为米保存）")
    parser.add_argument("--xy", choices=("survey", "math"), default="survey",
                        help="只有 x/y 列时的含义：survey（测量习惯 x=北, y=东，默认）或 math（x=东）")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--a-mm", type=float, help="GSI 距离先验 a（mm）")
    parser.add_argument("--b-ppm", type=float, help="GSI 距离先验 b（ppm）")
    parser.add_argument("--sigma", type=float, help="GSI 方向先验 σ（″）")
    _add_reduction_args(parser)
    args = parser.parse_args(argv)
    if not args.points.is_file():
        parser.error(f"点文件不存在：{args.points}")
    if args.observations is not None and not args.observations.is_file():
        parser.error(f"观测文件不存在：{args.observations}")
    from .fieldio import FieldImportError, create_project, guess_format
    pfmt = ("json" if args.points.suffix.lower() == ".json" else "csv") if args.points_format == "auto" else args.points_format
    ofmt = (guess_format(args.observations.name) if args.observations else "csv") if args.format == "auto" else args.format
    options = {"a_mm": args.a_mm, "b_ppm": args.b_ppm, "sigma_arcsec": args.sigma} if ofmt == "gsi" else {}
    try:
        summary = create_project(
            args.project, args.points.read_text(encoding="utf-8-sig"), points_format=pfmt,
            observations_text=args.observations.read_text(encoding="utf-8-sig") if args.observations else None,
            observations_format=ofmt, name=args.name or args.project.stem, crs=args.crs, unit=args.unit, xy=args.xy,
            overwrite=args.overwrite,
            source={"points": args.points.name, "observations": args.observations.name if args.observations else None},
            reduce=_reduction_options(args) if args.reduce else None, **options)
    except (FieldImportError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def tiles_main(argv=None):
    if argv and argv[0] == "import-orthophoto":
        parser = argparse.ArgumentParser(prog="ctrlnet tiles import-orthophoto")
        parser.add_argument("source", type=Path, help="本地 uint8 GeoTIFF 或显式缩放的 uint16 / int16 / float32 / float64 灰度/RGB GeoTIFF（int16 使用 nodata/mask）")
        parser.add_argument("output", type=Path, help="新 MBTiles 文件（不覆盖）")
        parser.add_argument("--min-zoom", type=int)
        parser.add_argument("--max-zoom", type=int)
        parser.add_argument("--auto-zoom", action="store_true", help="按投影像素大小选择最高 zoom 并生成概览；仍受 max-tiles 限制")
        parser.add_argument("--fit-tile-budget", action="store_true", help="配合 auto-zoom，允许降低最高 zoom 以适应瓦片上限")
        parser.add_argument("--max-tiles", type=int, default=4096)
        parser.add_argument("--display-range", nargs=2, type=float, metavar=("LOW", "HIGH"),
                            help="uint16 / int16 / float32 / float64 显示范围，线性缩放至 0–255；范围外截断，原文件不变")
        parser.add_argument("--attribution", required=True, help="来源与许可说明；仅导入获准缓存的影像")
        args = parser.parse_args(argv[1:])
        from .tiles import orthophoto_to_mbtiles
        try:
            if args.fit_tile_budget and not args.auto_zoom:
                raise ValueError("fit-tile-budget 需要 auto-zoom")
            if args.auto_zoom and (args.min_zoom is not None or args.max_zoom is not None):
                raise ValueError("auto-zoom 不能与 min-zoom / max-zoom 同时使用")
            if not args.auto_zoom and (args.min_zoom is None or args.max_zoom is None or
                                      not 0 <= args.min_zoom <= args.max_zoom <= 30):
                raise ValueError("需要 0 <= min-zoom <= max-zoom <= 30")
            count = orthophoto_to_mbtiles(args.source, args.output,
                None if args.auto_zoom else range(args.min_zoom, args.max_zoom+1), attribution=args.attribution,
                max_tiles=args.max_tiles, display_range=args.display_range,
                fit_tile_budget=args.fit_tile_budget)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        result = {"path": str(args.output), "count": count}
        if args.fit_tile_budget:
            from .tiles import MBTiles
            with MBTiles(args.output, readonly=True) as db:
                meta = db.metadata
            result.update(native_zoom=int(meta['ctrlnet:native_zoom']),
                          selected_zoom=int(meta['ctrlnet:selected_zoom']),
                          minzoom=int(meta['minzoom']), maxzoom=int(meta['maxzoom']))
            result['resolution_reduced'] = result['selected_zoom'] < result['native_zoom']
        print(json.dumps(result, ensure_ascii=False))
        return 0
    parser = argparse.ArgumentParser(prog="ctrlnet tiles", description="检查离线 MBTiles、导出 XYZ；import-orthophoto 导入 GeoTIFF（需要 tiles extra）")
    parser.add_argument("path", type=Path, help="MBTiles 文件")
    parser.add_argument("--out", type=Path, help="可选 XYZ 导出目录")
    args = parser.parse_args(argv)
    from .tiles import MBTiles
    with MBTiles(args.path, readonly=True) as db:
        result = {"metadata": db.metadata, "count": db.connection.execute("SELECT count(*) FROM tiles").fetchone()[0]}
        if args.out:
            result["exported"] = db.export_xyz(args.out)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def network_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet network",
        description="水准网 / GNSS 三维基线网实测平差（整体检验 + 粗差探测），输入 JSON 或 点CSV + 观测CSV")
    parser.add_argument("file", type=Path, help="网 JSON（含 type/points/observations|baselines）或点 CSV")
    parser.add_argument("observations", type=Path, nargs="?", help="观测/基线 CSV（点文件为 CSV 时必填）")
    parser.add_argument("--type", choices=("leveling", "gnss3d"), help="网类型（CSV 输入必填；JSON 中可省）")
    parser.add_argument("--test", choices=("w", "tau"), default="w", help="粗差探测：Baarda w 或 Pope τ")
    parser.add_argument("--alpha", type=float, default=0.001, help="数据探测显著性（默认 0.001 → w 临界 3.29）")
    parser.add_argument("--reliability-alpha", type=float, default=None, metavar="A0",
                        help="可靠性 α0（双侧，默认 0.001，Baarda 1968）；与 --alpha（数据探测）分开")
    parser.add_argument("--reliability-power", type=float, default=None, metavar="P",
                        help="可靠性检验功效（默认 0.80，Baarda 1968）")
    parser.add_argument("--joint-snooping", choices=("chi2", "f"), default=None,
                        help="整条基线联合探测（仅 GNSS 三维基线，默认关＝分量 Baarda w）：chi2（T_q，σ0 已知，Teunissen 2024）或 f（Studentized F，σ0 未知，Kok 1984）；逐轮剔除 p 值最小者")
    parser.add_argument("--max-remove", type=int, help="最多剔除观测/基线数")
    parser.add_argument("--robust", choices=("none", "huber", "igg3"), default="none", help="附加稳健估计（IGG-III / Huber 等价权迭代）")
    parser.add_argument("--robust-k0", type=float, default=None, metavar="K0", help="IGG-III k0（默认 1.5）")
    parser.add_argument("--robust-k1", type=float, default=None, metavar="K1", help="IGG-III k1（默认 3.0）")
    parser.add_argument("--robust-c", type=float, default=None, metavar="C", help="Huber c（默认 1.345）")
    parser.add_argument("--robust-scale", choices=("prior", "mad"), default=None, help="标准化残差尺度（默认 prior：σ0 = 1）")
    parser.add_argument("--leveling-datum", default=None, metavar="DATUM",
                        help="水准基准：auto / fixed / weighted / free / quasi")
    parser.add_argument("--quasi-stable", default=None, metavar="NAMES", help="拟稳点名，逗号分隔")
    parser.add_argument("--format", choices=("json", "md"), default="json")
    parser.add_argument("--out", type=Path, help="写入文件（默认标准输出）")
    args = parser.parse_args(argv)
    from .measured_networks import MeasuredNetworkError, adjust_network_measured, load_network_input, network_report_markdown
    try:
        data = load_network_input(args.file, args.observations, args.type)
        rk = {}
        if args.robust != "none":
            from .measured import robust_kwargs
            rp = robust_kwargs({k: v for k, v in (("k0", args.robust_k0), ("k1", args.robust_k1), ("c", args.robust_c),
                                                  ("scale", args.robust_scale)) if v is not None})
            rk = {"robust": args.robust, "robust_k0": rp["k0"], "robust_k1": rp["k1"], "robust_c": rp["c"],
                  "robust_scale": rp["scale"]}
        qs = [x.strip() for x in (args.quasi_stable or "").split(",") if x.strip()] or None
        if args.joint_snooping:
            if str(data.get("type") or data.get("network_type") or "").lower() not in ("gnss3d", "gnss", "gps"):
                raise MeasuredNetworkError("--joint-snooping 只用于 gnss3d 网")
            rk["joint_snooping"] = args.joint_snooping
        result = adjust_network_measured(data, test=args.test, alpha=args.alpha, max_remove=args.max_remove,
                                         datum=args.leveling_datum, quasi_stable=qs,
                                         reliability_alpha=args.reliability_alpha,
                                         reliability_power=args.reliability_power, **rk)
    except (MeasuredNetworkError, OSError, ValueError) as exc:
        print(f"ctrlnet network: {exc}", file=sys.stderr)
        return 2
    content = network_report_markdown(result) if args.format == "md" else json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
    else:
        print(content)
    return 0


def repeats_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet repeats",
        description="往返 / 对向 / 重复观测：配对识别、较差统计、超限标记（只统计，不改动任何观测；限差只在给出等级或手填值时判定）")
    parser.add_argument("project", type=Path, help="工程文件（.sqlite）")
    parser.add_argument("--scenario", help="方案 id（默认工程的默认方案）")
    parser.add_argument("--config", metavar="JSON|FILE", help="repeats 设置：families、correlation、tolerance、trig 等（docs/repeated_observations.md）")
    parser.add_argument("--families", help="观测族，逗号分隔：distance,leveling,trig（默认 distance,leveling）")
    parser.add_argument("--leveling-grade", help="水准往返较差限差等级 2 / 3 / 4（k√L，平原）；不给就不判定")
    parser.add_argument("--trig-grade", help="三角高程对向较差等级 四等 / 五等（表 4.3.2）；不给就不判定")
    parser.add_argument("--distance-grade", help="测距往返较差等级 三等 / 四等 / 一级…（表 3.3.16，仪器 --instrument-mm）；不给就不判定")
    parser.add_argument("--instrument-mm", type=float, default=10.0, help="测距仪器等级 5 或 10（mm 级），默认 10")
    parser.add_argument("--format", choices=("json", "md"), default="md")
    parser.add_argument("--out", type=Path, help="写入文件（默认标准输出）")
    parser.add_argument("--strict", action="store_true", help="有超限组时退出码为 1")
    args = parser.parse_args(argv)
    import json as _json
    from .measured import MeasuredDataError
    from .repeats import RepeatsError, identify, load_context, normalize_settings, repeats_markdown, settings_from_cli
    from .store import snapshot
    try:
        raw = settings_from_cli(None, args.config) or {}
        raw.setdefault("mode", "individual")
        if args.families:
            raw["families"] = [f.strip() for f in args.families.split(",") if f.strip()]
        tol = dict(raw.get("tolerance") or {})
        if args.leveling_grade:
            tol["leveling"] = {"grade": args.leveling_grade}
        if args.trig_grade:
            tol["trig"] = {"grade": args.trig_grade}
        if args.distance_grade:
            tol["distance"] = {"grade": args.distance_grade, "instrument_mm": args.instrument_mm}
        if tol:
            raw["tolerance"] = tol
        settings = normalize_settings(raw)
        ctx = load_context(args.project, args.scenario) if "trig" in settings["families"] else None
        snap = snapshot(args.project, args.scenario)
        report = identify(snap["payload"], settings, context=ctx)
    except (RepeatsError, MeasuredDataError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    content = _json.dumps(report, ensure_ascii=False, indent=2) + "\n" if args.format == "json" else "\n".join(repeats_markdown(report, "#")) + "\n"
    if args.out:
        args.out.write_text(content, encoding="utf-8")
    else:
        print(content, end="")
    return 1 if args.strict and report["n_flagged"] else 0


def closures_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet closures",
        description="平差前闭合差检核：水准环 / 附合路线 / 往返测段（k√L），GNSS 独立环 / 附合路线 / 重复基线（GB/T 18314）")
    parser.add_argument("file", type=Path, nargs="?", help="网 JSON 或点 CSV（与 ctrlnet network 相同）；用 --project 时省略")
    parser.add_argument("observations", type=Path, nargs="?", help="观测/基线 CSV（点文件为 CSV 时必填）")
    parser.add_argument("--type", choices=("leveling", "gnss3d"), help="网类型（CSV 输入必填）")
    parser.add_argument("--project", type=Path, help="工程文件（.sqlite）：检核方案中的水准和 GNSS 三维观测")
    parser.add_argument("--scenario", help="方案 id（默认工程的默认方案）")
    parser.add_argument("--grade", default="3", help="水准等级 2 / 3 / 4（±4 / 12 / 20 √L mm，平原）或系数 k（mm/√km），默认 3")
    parser.add_argument("--gnss-a", type=float, default=10.0, help="GNSS 接收机标称固定误差 a（mm），默认 10")
    parser.add_argument("--gnss-b", type=float, default=5.0, help="GNSS 接收机标称比例误差 b（ppm），默认 5")
    parser.add_argument("--gnss-rule", choices=("gb18314", "gb50026"), default="gb18314",
                        help="异步环限差：gb18314 = 3√n·σ（默认），gb50026 = 2√n·σ（GB 50026-2020 §3.2.12，与 2007 §3.2.11 系数相同）")
    parser.add_argument("--terrain", choices=("plain", "mountain"), default="plain",
                        help="水准地形：mountain = 三 / 四等环线与附合路线用山区限差 ±15√L / ±25√L（GB/T 12898 表 9）；"
                             "有 n_stations 时按测站数折算（每千米 --stations-per-km 站）")
    parser.add_argument("--stations-per-km", type=float, default=16.0, help="山区按测站数折算时每千米测站数，默认 16（GB 50026 条文说明）")
    parser.add_argument("--leveling-standard", choices=("gb12898", "gb50026-2020"), default="gb12898",
                        help="水准限差规范：gb12898（默认，GB/T 12898 山区 15√L/25√L，测站数用未取整 3.75√n/6.25√n）；"
                             "gb50026-2020 采用已核对的表 4.2.1 山地 4√n/6√n，往返较差与环线同栏")
    parser.add_argument("--gnss-ring-sides", choices=("off", "gb50026-2020"), default="off",
                        help="GNSS 闭合环 / 附合路线边数不宜多于 6 条（GB 50026-2020 §3.2.4(4)），只作提醒，默认关闭")
    parser.add_argument("--traverse-check", action="store_true",
                        help="按 GB 50026-2020 表 3.3.1 检核导线（产品模式；--project 时读工程元数据 traverses）")
    parser.add_argument("--traverses", type=Path, metavar="JSON",
                        help="导线定义 JSON（数组，或含 traverses 键）；可与网文件同用，也可单独使用，隐含 --traverse-check")
    parser.add_argument("--edm-check", action="store_true",
                        help="按 GB 50026-2020 表 3.3.16、4.3.2、4.3.3 检核测距与电磁波测距三角高程（产品模式；--project 时读工程元数据 edm_checks）")
    parser.add_argument("--edm-specs", type=Path, metavar="JSON",
                        help="测距 / 三角高程定义 JSON（含 ranging 数组和 / 或 trig_height 对象）；可与网文件或工程同用，也可单独使用，隐含 --edm-check")
    parser.add_argument("--auto-pair", action="store_true",
                        help="--project 时，从工程已有观测自动配对导线 / 测距往返 / 三角高程对向观测取数（设置取自工程元数据 edm_checks.auto；手填定义优先），"
                             "配对规则和无法配对的观测写在结果的 pairing 里")
    parser.add_argument("--gnss-grade", default="", help="GNSS 级别 B/C/D/E（表 3 边数上限与表 2 平均边长），留空只统计不判定")
    parser.add_argument("--edition", choices=("2009", "2024"), default="2024",
                        help="GB/T 18314 版本（表 2 平均边长 C/E 级不同；表 3 边数上限相同）。默认 2024")
    parser.add_argument("--max-async-n", type=int, default=None, help="自定义异步环/附合路线边数上限（覆盖表 3）")
    parser.add_argument("--mean-length-km", type=float, default=None, help="自定义相邻点平均边长上限 km（覆盖表 2）")
    parser.add_argument("--no-infer-session", action="store_true", help="有起止时间时也不自动推断 session")
    parser.add_argument("--min-indep-per-point", type=int, help="每点独立基线下限（默认只列出；3 为教材原则，非 GB/T 18314 条文）")
    parser.add_argument("--min-indep-ratio", type=float, help="独立基线 / 必要基线倍数下限（默认 1.5，GB 50026-2007 §3.2.4，不宜；0 不检核）")
    parser.add_argument("--min-sessions", type=float, help="每点观测时段数下限（默认：2009 表 5；2024 表 5 未核对，不套用）")
    parser.add_argument("--min-session-hours", type=float, help="时段长度下限，小时（默认：2009 表 5）")
    parser.add_argument("--format", choices=("json", "md"), default="md")
    parser.add_argument("--out", type=Path, help="写入文件（默认标准输出）")
    parser.add_argument("--strict", action="store_true", help="有超限项时退出码为 1")
    args = parser.parse_args(argv)
    from .closures import ClosureError, closures_from_payload, closures_markdown, gnss_closures, leveling_closures
    from .measured_networks import MeasuredNetworkError, load_network_input

    def _closure_inputs(a, ts, es):
        from .edm_pair import closure_inputs
        return closure_inputs(a.project, a.scenario, traverse_check=a.traverse_check, edm_check=a.edm_check,
                              auto_pair=a.auto_pair, manual_traverses=ts if a.traverse_check else None,
                              manual_edm=es)
    try:
        tspecs = None
        if args.traverses:
            import json as _json
            raw = _json.loads(args.traverses.read_text(encoding="utf-8"))
            tspecs = raw.get("traverses") if isinstance(raw, dict) else raw
            args.traverse_check = True
        elif args.traverse_check and args.project:
            from .traverse import project_specs
            tspecs = project_specs(args.project)
        especs = None
        if args.edm_specs:
            import json as _json
            especs = _json.loads(args.edm_specs.read_text(encoding="utf-8"))
            args.edm_check = True
        elif args.edm_check and args.project:
            from .edm import project_specs as _edm_project_specs
            especs = _edm_project_specs(args.project)
        if args.auto_pair and not args.project:
            parser.error("--auto-pair 需要 --project")
        if (args.traverses or args.edm_specs) and not args.project and not args.file:
            from .edm import edm_networks
            nets = []
            if args.traverses:
                from .traverse import traverse_closures
                nets.append(traverse_closures(tspecs or []))
            if args.edm_specs:
                nets.extend(edm_networks(especs))
            result = {"networks": nets, "n_failed": sum(n["n_failed"] for n in nets)}
        elif args.project:
            from .store import snapshot
            result = closures_from_payload(snapshot(args.project, args.scenario)["payload"], grade=args.grade,
                                           a_mm=args.gnss_a, b_ppm=args.gnss_b, gnss_rule=args.gnss_rule,
                                           terrain=args.terrain, stations_per_km=args.stations_per_km,
                                           leveling_standard=args.leveling_standard,
                                           gnss_grade=args.gnss_grade or None, edition=args.edition,
                                           max_async_n=args.max_async_n, mean_length_km=args.mean_length_km,
                                           infer_session=not args.no_infer_session,
                                           min_indep_per_point=args.min_indep_per_point, min_indep_ratio=args.min_indep_ratio,
                                           min_sessions=args.min_sessions, min_session_hours=args.min_session_hours,
                                           ring_sides=args.gnss_ring_sides, traverse_check=args.traverse_check,
                                           edm_check=args.edm_check,
                                           **_closure_inputs(args, tspecs, especs))
        elif args.file:
            data = load_network_input(args.file, args.observations, args.type)
            kind = str(data.get("type") or data.get("network_type") or "").lower()
            if kind in ("leveling", "levelling", "level"):
                net = leveling_closures(data.get("points") or [], data.get("observations") or [], grade=args.grade,
                                        terrain=args.terrain, stations_per_km=args.stations_per_km,
                                        leveling_standard=args.leveling_standard)
            elif kind in ("gnss3d", "gnss", "gps"):
                net = gnss_closures(data.get("points") or [], data.get("baselines") or data.get("observations") or [],
                                    a_mm=args.gnss_a, b_ppm=args.gnss_b, rule=args.gnss_rule,
                                    gnss_grade=args.gnss_grade or None, edition=args.edition,
                                    max_async_n=args.max_async_n, mean_length_km=args.mean_length_km,
                                    infer_session=not args.no_infer_session,
                                           min_indep_per_point=args.min_indep_per_point, min_indep_ratio=args.min_indep_ratio,
                                           min_sessions=args.min_sessions, min_session_hours=args.min_session_hours,
                                           ring_sides=args.gnss_ring_sides)
            else:
                raise ClosureError(f"未知网类型 {kind!r}（leveling 或 gnss3d）")
            result = {"networks": [net], "n_failed": net["n_failed"]}
            if args.traverse_check:
                from .traverse import traverse_closures
                if not tspecs or "angles_deg" not in tspecs[0]:
                    raise ClosureError("网文件模式下 --traverses 里的导线须直接给出 angles_deg / distances_m 等数值")
                tnet = traverse_closures(tspecs)
                result["networks"].append(tnet)
                result["n_failed"] += tnet["n_failed"]
            if args.edm_check:
                from .edm import edm_networks
                for enet in edm_networks(especs or {}):
                    result["networks"].append(enet)
                    result["n_failed"] += enet["n_failed"]
        else:
            parser.error("需要网文件、--project 或 --traverses")
    except (ClosureError, MeasuredNetworkError, KeyError, OSError, ValueError) as exc:
        print(f"ctrlnet closures: {exc}", file=sys.stderr)
        return 2
    content = closures_markdown(result) if args.format == "md" else json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
    else:
        print(content)
    return 1 if args.strict and result["n_failed"] else 0


def crs_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet crs",
        description="坐标系：中国 EPSG 表与已有横轴墨卡托、自定义地方独立坐标系（任意中央经线 / 加常数 / 投影高程面）、"
                    "投影正反算、基准间转换有没有公开参数、写入工程")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--format", choices=("json", "text"), default="text")
    sub = parser.add_subparsers(dest="action", required=True)
    ls = sub.add_parser("list", help="列出中国投影坐标系", parents=[common])
    ls.add_argument("--datum", help="cgcs2000 | xian1980 | beijing1954")
    ls.add_argument("--width", type=int, choices=(3, 6), help="分带宽度")
    info = sub.add_parser("info", help="一个 EPSG 或 TM: 坐标系的参数、椭球、适用区域或投影高程面", parents=[common])
    info.add_argument("crs")
    pr = sub.add_parser("project", help="经纬度 ↔ 平面坐标（同一基准内，纯投影，不做基准转换）", parents=[common])
    pr.add_argument("crs")
    pr.add_argument("--lat", type=float)
    pr.add_argument("--lon", type=float)
    pr.add_argument("--east", type=float)
    pr.add_argument("--north", type=float)
    st = sub.add_parser("status", help="两个基准之间 EPSG 有没有公布转换参数（cgcs2000 / xian1980 / beijing1954 / wgs84）", parents=[common])
    st.add_argument("source")
    st.add_argument("target")
    se = sub.add_parser("search", help="搜索中国坐标系表与已有 EPSG", parents=[common])
    se.add_argument("query", nargs="?", default="")
    se.add_argument("--lon", type=float)
    se.add_argument("--lat", type=float)
    se.add_argument("--limit", type=int, default=30)
    df = sub.add_parser("define", help="生成地方独立坐标系（TM: 字符串；h0 用椭球放大 a'=a(1+h0/R)）", parents=[common])
    df.add_argument("--ellipsoid", default="CGCS2000")
    df.add_argument("--cm", type=float, required=True, help="中央经线（度）")
    df.add_argument("--fe", type=float, default=500000.0, help="东加常数 m")
    df.add_argument("--fn", type=float, default=0.0, help="北加常数 m")
    df.add_argument("--k0", type=float, default=1.0, help="中央经线尺度")
    df.add_argument("--h0", type=float, default=0.0, help="投影高程面（椭球面以上 m）")
    df.add_argument("--lat0", type=float, help="计算 R 的参考纬度（h0≠0 时必填）")
    df.add_argument("--width", type=float, default=6.0, help="带宽（度，仅用于越带检查）")
    df.add_argument("--name", default="", help="名称")
    df.add_argument("--lat", type=float, help="可选：顺便正算这个点")
    df.add_argument("--lon", type=float)
    stt = sub.add_parser("set", help="把 CRS 写入工程（默认同椭球重算平面坐标）", parents=[common])
    stt.add_argument("project", type=Path)
    stt.add_argument("crs")
    stt.add_argument("--no-reproject", action="store_true", help="只改 CRS 标签，不改点的 E/N")
    args = parser.parse_args(argv)
    from . import china_crs
    from .tmcrs import define_tm, describe_crs, search_crs, tm_forward, tm_inverse, tm_params
    try:
        if args.action == "list":
            data = china_crs.list_projected(args.datum, args.width)
        elif args.action == "search":
            data = search_crs(args.query, lon=args.lon, lat=args.lat, limit=args.limit)
        elif args.action == "info":
            data = describe_crs(args.crs) or china_crs.geographic_crs(args.crs)
            if data is None:
                raise ValueError(f"{args.crs} 不是支持的 EPSG 或 TM: 坐标系")
        elif args.action == "define":
            p = define_tm(args.ellipsoid, args.cm, fe=args.fe, fn=args.fn, k0=args.k0,
                          h0=args.h0, lat0=args.lat0, zone_width=args.width, name=args.name)
            data = {"crs": p["crs"], "info": describe_crs(p["crs"])}
            if args.lat is not None and args.lon is not None:
                e, n = tm_forward(args.lat, args.lon, p)
                data["forward"] = {"lat": args.lat, "lon": args.lon, "E": e, "N": n}
        elif args.action == "set":
            from .store import set_project_crs
            data = set_project_crs(args.project, args.crs, reproject=not args.no_reproject)
        elif args.action == "project":
            p = tm_params(args.crs)
            if p is None and not str(args.crs).upper().startswith("TM:"):
                p = tm_params(f"EPSG:{args.crs}")
            if p is None:
                raise ValueError(f"{args.crs} 不是支持的 EPSG 或 TM: 投影坐标系")
            if args.lat is not None and args.lon is not None:
                e, n = tm_forward(args.lat, args.lon, p)
                data = {"crs": p["crs"], "lat": args.lat, "lon": args.lon, "E": e, "N": n}
            elif args.east is not None and args.north is not None:
                lat, lon = tm_inverse(args.east, args.north, p)
                data = {"crs": p["crs"], "E": args.east, "N": args.north, "lat": lat, "lon": lon}
            else:
                raise ValueError("需要 --lat --lon，或 --east --north")
        else:
            data = china_crs.transformation_status(args.source, args.target)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(f"ctrlnet crs: {exc}", file=sys.stderr)
        return 2
    if args.format == "json" or args.action in ("info", "define", "set", "project"):
        if args.format == "text" and args.action == "define":
            print(data["crs"])
            return 0
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif args.action in ("list", "search"):
        for r in data:
            ident = r.get("epsg") or r.get("id") or f"EPSG:{r.get('code')}"
            area = r.get("area_of_use") or ""
            if isinstance(area, dict):
                area = area.get("name") or ""
            print(f"{ident}\t{r['name']}\tCM {r['cm']:g}°E\t{r.get('ellipsoid','')}\t{area}")
        print(f"{len(data)} 个")
    elif args.action == "status":
        print(data["advice"])
        for o in data["operations"]:
            print(f"  {o['epsg']}  {o['name']}  {o['method']}  精度 {o['accuracy_m']} m  {o.get('area_of_use', '')}")
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    return 0



def plan_main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet plan",
        description="外业观测计划 / 极坐标放样表：网格坐标 → 全站仪读数（水平角、平距、斜距、天顶距，含投影、弧弦、折光改正）")
    parser.add_argument("--project", required=True, type=Path, help="工程文件（.sqlite）")
    parser.add_argument("--scenario", help="方案 id（默认工程的默认方案）")
    parser.add_argument("--station", help="放样：测站点（不给则按方案观测生成每个测站的观测计划）")
    parser.add_argument("--backsight", help="放样：后视点")
    parser.add_argument("--targets", help="放样：目标点，逗号分隔（默认全部其它点）")
    parser.add_argument("--hi", type=float, default=0.0, help="仪器高 m")
    parser.add_argument("--ht", type=float, default=0.0, help="目标（棱镜）高 m")
    parser.add_argument("--k", type=float, default=0.13, help="折光系数，默认 0.13")
    parser.add_argument("--surface", choices=("auto", "ellipsoid", "sealevel"), default="auto",
                        help="归算面：auto（有 h_ell / zeta_m / --geoid-n 时用椭球面，否则海平面）")
    parser.add_argument("--geoid-n", type=float, help="统一的高程异常 / 大地水准面差距 m")
    parser.add_argument("--format", choices=("md", "csv", "json"), default="md")
    parser.add_argument("--out", type=Path, help="写入文件（默认标准输出）")
    args = parser.parse_args(argv)
    from .fieldplan import PlanError, plan_csv, plan_markdown, project_plan
    try:
        plan = project_plan(args.project, args.scenario, station=args.station, backsight=args.backsight,
                            targets=[t.strip() for t in args.targets.split(",") if t.strip()] if args.targets else None,
                            hi=args.hi, ht=args.ht, refraction_k=args.k, surface=args.surface, geoid_n_m=args.geoid_n)
    except (PlanError, KeyError, OSError, ValueError) as exc:
        print(f"ctrlnet plan: {exc}", file=sys.stderr)
        return 2
    content = {"md": plan_markdown, "csv": plan_csv}.get(args.format, lambda p: json.dumps(p, ensure_ascii=False, indent=2))(plan)
    if args.out:
        args.out.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
    else:
        print(content)
    return 0


def geoid_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet geoid",
                                     description="大地水准面 / 高程异常格网：导入（GTX、ISG 2.0、ESRI ASCII、GeoTIFF）、查看、清除")
    parser.add_argument("action", choices=("import", "show", "clear"))
    parser.add_argument("file", nargs="?", type=Path, help="import 的格网文件")
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--format", choices=("auto", "gtx", "isg", "asc", "tif"), default="auto")
    parser.add_argument("--margin", type=float, default=0.1, help="裁剪时在工程点范围外保留的经纬度边距（度，默认 0.1）")
    args = parser.parse_args(argv)
    if not args.project.is_file():
        parser.error(f"工程文件不存在：{args.project}")
    from .geoidgrid import (GeoidGridError, project_point_latlon, clear_project_geoid, import_project_geoid,
                            project_geoid)
    if args.action == "import":
        if args.file is None or not args.file.is_file():
            parser.error("import 需要一个存在的格网文件")
        try:
            info = import_project_geoid(args.project, args.file, fmt=args.format, margin_deg=args.margin)
        except GeoidGridError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps({"stored": info}, ensure_ascii=False, indent=2))
        return 0
    if args.action == "clear":
        clear_project_geoid(args.project)
        print("已清除工程中的高程异常格网")
        return 0
    grid = project_geoid(args.project)
    if grid is None:
        print("工程中没有导入高程异常格网")
        return 1
    from .store import load_project
    points = []
    for name, lat, lon in project_point_latlon(load_project(args.project)):
        try:
            points.append({"name": name, "lat": lat, "lon": lon, "zeta_m": grid.undulation(lat, lon)})
        except GeoidGridError as exc:
            points.append({"name": name, "lat": lat, "lon": lon, "zeta_m": None, "error": str(exc)})
    print(json.dumps({"grid": grid.describe(), "points": points}, ensure_ascii=False, indent=2))
    return 0


def projects_main(argv=None):
    """``ctrlnet projects``：工程库（多个工程文件）的列表、新建、复制、重命名、归档/恢复/永久删除、最近打开。"""
    from .library import SORT_KEYS, Library, LibraryError
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--library", type=Path, help="工程库目录（默认 CTRLNET_LIBRARY 或用户数据目录下 ctrlnet/projects）")
    common.add_argument("--json", action="store_true", help="输出 JSON")
    parser = argparse.ArgumentParser(prog="ctrlnet projects", description="工程库：多工程管理（每个 .sqlite 是一个独立工程）")
    sub = parser.add_subparsers(dest="action", required=True)
    ls = sub.add_parser("list", help="列出工程（搜索/排序/元数据）", parents=[common])
    ls.add_argument("--q", help="按名称/标识/CRS/说明搜索")
    ls.add_argument("--sort", choices=SORT_KEYS, default="updated")
    ls.add_argument("--order", choices=("asc", "desc"))
    ls.add_argument("--archived", action="store_true", help="列出归档里的工程")
    nw = sub.add_parser("new", help="新建空工程", parents=[common])
    nw.add_argument("name")
    nw.add_argument("--crs")
    nw.add_argument("--description")
    cp = sub.add_parser("copy", help="复制工程（副本独立，一致性在线备份）", parents=[common])
    cp.add_argument("key")
    cp.add_argument("name", help="副本的工程名")
    rn = sub.add_parser("rename", help="改工程显示名（文件名和标识不变）", parents=[common])
    rn.add_argument("key")
    rn.add_argument("name")
    ar = sub.add_parser("archive", help="归档（可恢复；需 --yes）", parents=[common])
    ar.add_argument("key")
    ar.add_argument("--yes", action="store_true", help="确认归档")
    rs = sub.add_parser("restore", help="从归档恢复", parents=[common])
    rs.add_argument("key", help="归档项标识（projects list --archived 里的 key）")
    pg = sub.add_parser("purge", help="永久删除已归档的工程（需 --confirm-name 逐字写工程名）", parents=[common])
    pg.add_argument("key")
    pg.add_argument("--confirm-name", required=True)
    rc = sub.add_parser("recent", help="最近打开的工程", parents=[common])
    rc.add_argument("--limit", type=int, default=10)
    inf = sub.add_parser("info", help="一个工程的元数据", parents=[common])
    inf.add_argument("key")
    op = sub.add_parser("opened", help="把一个工程文件记为最近打开（库内标识或文件路径）", parents=[common])
    op.add_argument("target")
    args = parser.parse_args(argv)
    lib = Library(args.library)

    def show(rows):
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return
        if isinstance(rows, dict):
            rows = [rows]
        if not rows:
            print("（没有工程）")
            return
        print(f"{'标识':<24} {'名称':<22} {'CRS':<14} {'点':>5} {'观测':>6} {'修改时间 (UTC)':<20} 状态")
        for r in rows:
            flag = "归档" if r.get("archived") else ("库外" if r.get("external") else "")
            if r.get("status") != "ok":
                flag += " 不可读：" + str(r.get("error"))
            print(f"{r['key']:<24} {str(r.get('name') or ''):<22} {str(r.get('crs') or '-'):<14} "
                  f"{r['n_points'] if r.get('n_points') is not None else '-':>5} "
                  f"{r['n_observations'] if r.get('n_observations') is not None else '-':>6} "
                  f"{str(r.get('updated_at') or '-')[:19]:<20} {flag}")

    try:
        if args.action == "list":
            show(lib.list(q=args.q, sort=args.sort, order=args.order, archived=args.archived))
        elif args.action == "new":
            show(lib.create(args.name, crs=args.crs, description=args.description))
        elif args.action == "copy":
            show(lib.copy(args.key, args.name))
        elif args.action == "rename":
            show(lib.rename(args.key, args.name))
        elif args.action == "archive":
            show(lib.archive(args.key, confirm=bool(args.yes)))
        elif args.action == "restore":
            show(lib.restore(args.key))
        elif args.action == "purge":
            print(json.dumps(lib.purge(args.key, confirm_name=args.confirm_name), ensure_ascii=False))
        elif args.action == "recent":
            show(lib.recent(args.limit))
        elif args.action == "info":
            show(lib.get(args.key))
        elif args.action == "opened":
            path = Path(args.target)
            if not path.is_file():
                path = lib.resolve(args.target)
            lib.record_open(path)
            print(f"已记入最近打开：{path.resolve()}")
    except LibraryError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    descriptions = {"helmert": "JSON seven-parameter Cartesian transform", "adjust": "计算与缓存工程平差结果", "geoid": "导入/查看高程异常格网（GTX/ISG/ASCII/GeoTIFF）", "gridshift": "水平格网改正（NTv2 / GeoTIFF，含子格网）", "import": "导入外业观测（CSV/JSON/GSI）", "reduce": "外业观测归算至投影面（斜距→平距→椭球面→高斯/UTM 平面）", "new": "由通用点/观测文件新建工程", "network": "水准网/GNSS 三维基线网实测平差", "closures": "平差前闭合差检核（水准环/附合路线，GNSS 独立环）", "repeats": "往返/对向/重复观测：配对识别、较差统计、超限标记", "plan": "外业观测计划 / 极坐标放样表", "crs": "坐标系（中国 EPSG / 已有横轴墨卡托 / 自定义 TM）参数、投影正反算、写入工程、转换参数有无", "report": "生成设计报告", "package": "导出、检查与导入工程包", "projects": "工程库：多工程列表/新建/复制/重命名/归档/恢复/删除/最近打开", "serve": "启动离线网页地图", "tiles": "检查或导出离线瓦片", "basemap": "项目影像底图来源：用户 XYZ 模板 / WMTS（GetCapabilities）、探测、缓存、离线 MBTiles 导出"}
    parser = argparse.ArgumentParser(prog="ctrlnet", description="CTRLNET 控制网设计工具")
    from . import __version__
    parser.add_argument("--version", action="version", version=f"ctrlnet {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, description in descriptions.items():
        subparsers.add_parser(name, help=description, add_help=False)
    # Dispatch untouched arguments so each existing parser retains its own validation/help.
    args = parser.parse_args(argv[:1])
    if args.command == "helmert":
        from .helmert_cli import main as run
        return run(argv[1:])
    if args.command == "adjust":
        return adjust_main(argv[1:])
    if args.command == "geoid":
        return geoid_main(argv[1:])
    if args.command == "gridshift":
        from .gridshift_cli import main as run
        return run(argv[1:])
    if args.command == "import":
        return import_main(argv[1:])
    if args.command == "new":
        return new_main(argv[1:])
    if args.command == "reduce":
        return reduce_main(argv[1:])
    if args.command == "tiles":
        return tiles_main(argv[1:])
    if args.command == "basemap":
        from .basemap_cli import main as run
        return run(argv[1:])
    if args.command == "network":
        return network_main(argv[1:])
    if args.command == "closures":
        return closures_main(argv[1:])
    if args.command == "repeats":
        return repeats_main(argv[1:])
    if args.command == "plan":
        return plan_main(argv[1:])
    if args.command == "crs":
        return crs_main(argv[1:])
    if args.command == "projects":
        return projects_main(argv[1:])
    if args.command == "report":
        from .report import main as run
    elif args.command == "package":
        from .package import main as run
    else:
        from .webmap.__main__ import main as run
    return run(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
