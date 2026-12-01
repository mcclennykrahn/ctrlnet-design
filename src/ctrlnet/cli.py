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
    parser.add_argument("--alpha", type=float, default=0.001, help="粗差探测显著性（默认 0.001，|w|>3.29）")
    parser.add_argument("--robust", choices=("none", "huber", "igg3"), default="none", help="附加稳健估计")
    parser.add_argument("--format", choices=("json", "md"), default="json", help="输出格式（md 仅用于 --measured）")
    args = parser.parse_args(argv)
    if not args.project.is_file():
        parser.error(f"工程文件不存在：{args.project}")
    if args.format == "md" and not args.measured:
        parser.error("--format md 需要 --measured")
    if args.measured:
        from .exceptions import AdjustmentError
        from .measured import MeasuredDataError, measured_report_markdown, run_measured_adjustment
        if not 0.0 < args.alpha < 0.5:
            parser.error("--alpha 必须在 (0, 0.5) 内")
        try:
            result = run_measured_adjustment(args.project, args.scenario, test=args.test, alpha=args.alpha,
                                             robust=args.robust, force=args.force)
        except MeasuredDataError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except AdjustmentError as exc:
            print(f"平差失败：{exc}", file=sys.stderr)
            return 2
        content = measured_report_markdown(result) if args.format == "md" else json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    else:
        from .store import get_or_compute_result
        result = get_or_compute_result(args.project, args.scenario, force=args.force)
        content = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(content, encoding="utf-8")
    else:
        print(content, end="")
    return 0


def tiles_main(argv=None):
    parser = argparse.ArgumentParser(prog="ctrlnet tiles", description="检查离线 MBTiles 或导出 XYZ PNG 目录（需要 tiles extra）")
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


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    descriptions = {"helmert": "JSON seven-parameter Cartesian transform", "adjust": "计算与缓存工程平差结果", "report": "生成设计报告", "package": "导出、检查与导入工程包", "serve": "启动离线网页地图", "tiles": "检查或导出离线瓦片"}
    parser = argparse.ArgumentParser(prog="ctrlnet", description="CTRLNET 控制网设计工具")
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
    if args.command == "tiles":
        return tiles_main(argv[1:])
    if args.command == "report":
        from .report import main as run
    elif args.command == "package":
        from .package import main as run
    else:
        from .webmap.__main__ import main as run
    return run(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
