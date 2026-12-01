"""``ctrlnet helmert`` — Helmert / datum transformations.

* ``estimate input.json|csv`` — legacy JSON ``{src, dst, weights}`` keeps the first-order ``params`` (rad/ppm,
  position vector) and adds an ``epsg`` block (published-style parameters, σ, residuals, σ0) for
  ``--model/--convention/--exact/--pivot``; a CSV of common points (``name,xs,ys,zs,xt,yt,zt`` or
  ``name,lat_s,lon_s,h_s,lat_t,lon_t,h_t``) gives the ``epsg`` result only.  ``--report out.md`` writes a report.
* ``forward|inverse input.json`` — legacy ``{points, params}`` (first-order, exact linear inverse) or
  ``{points, helmert: {tx…ds, convention, pivot, rates, epoch}}`` with ``--exact``, ``--method``, ``--epoch``.
* ``project project.sqlite --params h.json --out new.sqlite`` — transform all points and 3-D GNSS baselines into a
  new project file (``--dry-run`` previews).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .helmert import Helmert, HelmertError, estimate, estimate_transformation, forward, inverse


def _helmert_from(data):
    if isinstance(data, dict):
        for key in ("helmert", "parameters", "epsg"):
            if isinstance(data.get(key), dict):
                inner = data[key]
                return _helmert_from(inner) if key == "epsg" else Helmert.from_mapping(inner)
        return Helmert.from_mapping(data)
    raise HelmertError("参数文件需为 JSON 对象（tx…ds、convention …）")


def _estimate_kwargs(args):
    return {"model": args.model, "convention": args.convention, "exact": args.exact,
            "pivot": "centroid" if args.pivot == "centroid" else None}


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="ctrlnet helmert",
        description="Helmert 7/3-parameter (EPSG 1033/1032/1031, Molodensky-Badekas, time-dependent) datum transformations.",
    )
    parser.add_argument("operation", choices=["estimate", "forward", "inverse", "project"])
    parser.add_argument("input", type=Path, help="JSON / CSV input, or the project .sqlite for 'project'")
    parser.add_argument("--out", type=Path, help="Output JSON (default stdout); for 'project' the new project file")
    parser.add_argument("--model", choices=("7p", "3p"), default="7p")
    parser.add_argument("--convention", choices=("position_vector", "coordinate_frame", "pv", "cf"), default="position_vector")
    parser.add_argument("--exact", action="store_true", help="exact compounded rotation matrix instead of the small-angle one")
    parser.add_argument("--pivot", choices=("none", "centroid"), default="none",
                        help="estimate: Molodensky-Badekas with the source centroid as pivot")
    parser.add_argument("--src-ellipsoid", default="WGS84", help="CSV lat/lon/h source ellipsoid")
    parser.add_argument("--dst-ellipsoid", default="WGS84", help="CSV lat/lon/h target ellipsoid")
    parser.add_argument("--report", type=Path, help="estimate: write a Markdown report")
    parser.add_argument("--symmetric", action="store_true",
                        help="estimate (CSV): source coordinates carry errors too (Gauss-Helmert / weighted total LS)")
    parser.add_argument("--src-sigma-mm", type=float, help="estimate (CSV): σ of every source coordinate (mm)")
    parser.add_argument("--dst-sigma-mm", type=float, help="estimate (CSV): σ of every target coordinate (mm)")
    parser.add_argument("--snoop", action="store_true",
                        help="estimate (CSV): iterative data snooping, remove outlying common points and list them")
    parser.add_argument("--alpha", type=float, default=0.001, help="estimate: significance level of the outlier test")
    known = parser.add_mutually_exclusive_group()
    known.add_argument("--sigma-known", dest="sigma_known", action="store_const", const=True,
                       help="weights are absolute (1/σ²): Baarda w-test with σ0 = 1 (default when σ are given in mm)")
    known.add_argument("--sigma-unknown", dest="sigma_known", action="store_const", const=False,
                       help="weights are relative: Pope τ-test with σ̂0")
    parser.add_argument("--method", choices=("exact", "approximate", "transpose"), default="exact",
                        help="reverse formula: exact solve, EPSG sign reversal, or PROJ's transpose")
    parser.add_argument("--epoch", type=float, help="coordinate epoch for time-dependent parameters")
    parser.add_argument("--params", type=Path, help="project: JSON parameter file")
    parser.add_argument("--reverse", action="store_true", help="project: apply the reverse transformation")
    parser.add_argument("--target-crs", help="project: target CRS (default: unchanged)")
    parser.add_argument("--source-ellipsoid", help="project: source ellipsoid (default: from the project CRS)")
    parser.add_argument("--target-ellipsoid", help="project: target ellipsoid (default: from the target CRS)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--rows", action="store_true", help="project: print per-point rows")
    args = parser.parse_args(argv)
    try:
        if args.operation == "project":
            return _project(args, parser)
        text = args.input.read_text(encoding="utf-8-sig")
        if args.operation == "estimate" and args.input.suffix.lower() in (".csv", ".txt", ".tsv"):
            from .datum_transform import DatumTransformError, estimate_from_text
            try:
                output = {"operation": "estimate",
                          "epsg": estimate_from_text(text, src_ellipsoid=args.src_ellipsoid,
                                                     dst_ellipsoid=args.dst_ellipsoid, symmetric=args.symmetric,
                                                     src_sigma_mm=args.src_sigma_mm, dst_sigma_mm=args.dst_sigma_mm,
                                                     snoop=args.snoop, alpha=args.alpha, sigma_known=args.sigma_known,
                                                     **_estimate_kwargs(args))}
            except DatumTransformError as exc:
                raise ValueError(str(exc)) from exc
        else:
            payload = json.loads(text)
            if not isinstance(payload, dict):
                raise ValueError("input must be a JSON object")
            if args.operation == "estimate":
                result = estimate(payload["src"], payload["dst"], payload.get("weights"))
                output = {"params": result.params.tolist(), "covariance": result.covariance.tolist(),
                          "residuals": result.residuals.tolist(), "sigma0_sq": result.sigma0_sq,
                          "model": "first-order position-vector"}
                est = estimate_transformation(payload["src"], payload["dst"], weights=payload.get("weights"),
                                              src_weights=payload.get("src_weights"), alpha=args.alpha,
                                              sigma_known=bool(args.sigma_known),
                                              names=payload.get("names"), **_estimate_kwargs(args))
                from .datum_transform import estimate_markdown
                output["epsg"] = est.as_dict()
                output["epsg"]["markdown"] = estimate_markdown(output["epsg"])
            elif isinstance(payload.get("helmert"), dict):
                h = Helmert.from_mapping(payload["helmert"])
                epoch = args.epoch if args.epoch is not None else payload.get("epoch")
                pts = (h.apply(payload["points"], exact=args.exact, epoch=epoch) if args.operation == "forward"
                       else h.reverse(payload["points"], method=args.method, exact=args.exact, epoch=epoch))
                output = {"points": pts.tolist(), "helmert": h.as_dict(), "exact_rotation": args.exact,
                          "method": None if args.operation == "forward" else args.method, "epoch": epoch}
            else:
                transform = forward if args.operation == "forward" else inverse
                output = {"points": transform(payload["points"], payload["params"]).tolist(),
                          "model": "first-order position-vector"}
            output.setdefault("operation", args.operation)
            if "params" in output or args.operation in ("forward", "inverse") and "helmert" not in output:
                output.update({"coordinate_unit": "metre",
                               "parameter_units": ["m", "m", "m", "rad", "rad", "rad", "ppm"]})
        output["operation"] = args.operation
        content = json.dumps(output, indent=2, allow_nan=False, ensure_ascii=False) + "\n"
        if args.report is not None:
            if "epsg" not in output:
                raise ValueError("--report 仅用于 estimate")
            args.report.write_text(output["epsg"]["markdown"], encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        parser.error(str(exc))
    if args.out:
        args.out.write_text(content, encoding="utf-8")
    else:
        print(content, end="")
    return 0


def _project(args, parser):
    from .datum_transform import DatumTransformError, transform_project
    if not args.input.is_file():
        parser.error(f"工程文件不存在：{args.input}")
    if args.params is None:
        parser.error("project 需要 --params 参数文件")
    h = _helmert_from(json.loads(args.params.read_text(encoding="utf-8-sig")))
    try:
        summary = transform_project(args.input, h, out_path=args.out, reverse=args.reverse, method=args.method,
                                    exact=args.exact, epoch=args.epoch, target_crs=args.target_crs,
                                    source_ellipsoid=args.source_ellipsoid, target_ellipsoid=args.target_ellipsoid,
                                    dry_run=args.dry_run, overwrite=args.overwrite)
    except (DatumTransformError, HelmertError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not args.rows:
        summary.pop("rows", None)
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=float))
    return 0
