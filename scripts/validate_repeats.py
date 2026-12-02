"""Simulation check of the two repeated-observation modes (``individual`` vs ``mean``) of :mod:`ctrlnet.repeats`.

Fresh seeds (default 9301..9360, never used by any earlier check).  For every experiment the truth is known, observations
are simulated with a *correlated* noise model (repeats share a common error) and with an *independent* control that has the
same per-observation variance.  Each run goes through the real product path (``run_measured_adjustment``).

Reported per (experiment, noise, mode): pooled sigma0_hat^2 (= sum vtPv / sum dof, expected 1), 95 % coverage of the
coordinate (height) errors against the prior-sigma0 = 1 standard deviations, and the coordinate RMS error in mm.

    python scripts/validate_repeats.py [--seeds 9301:9361] [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from math import cos, hypot, sin, sqrt
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ctrlnet.measured import run_measured_adjustment  # noqa: E402
from ctrlnet.reduction import slope_to_arc  # noqa: E402
from ctrlnet.store import save_project  # noqa: E402

Z95 = 1.959963984540054
R = 6371000.0


def _tmp() -> Path:
    return Path(tempfile.mkdtemp(prefix="ctrlnet-rep-")) / "p.sqlite"


def _stats(runs):
    """runs: list of (vtpv, dof, [(err_mm, sigma_prior_mm), ...])"""
    vt = sum(r[0] for r in runs)
    dof = sum(r[1] for r in runs)
    errs = [e for r in runs for e in r[2]]
    cover = sum(1 for e, s in errs if abs(e) <= Z95 * s) / len(errs)
    rms = sqrt(sum(e * e for e, _ in errs) / len(errs))
    z2 = sum((e / s) ** 2 for e, s in errs) / len(errs)
    return {"sigma0_sq": vt / dof, "coverage95": cover, "rms_mm": rms, "mean_z2": z2, "n_runs": len(runs), "n_coords": len(errs), "dof_per_run": dof / len(runs)}


# ---------------------------------------------------------------------------------------------- planar distances
PLAN_FIXED = {"F1": (0.0, 0.0), "F2": (1000.0, 0.0), "F3": (1000.0, 1000.0), "F4": (0.0, 1000.0)}
PLAN_FREE = {"P1": (350.0, 300.0), "P2": (650.0, 320.0), "P3": (680.0, 700.0), "P4": (320.0, 680.0)}
PLAN_LINES = [("P1", "F1"), ("P1", "F2"), ("P1", "P2"), ("P1", "P4"), ("P2", "F2"), ("P2", "F3"), ("P2", "P3"), ("P3", "F3"),
              ("P3", "F4"), ("P3", "P4"), ("P4", "F4"), ("P4", "F1"), ("P1", "P3"), ("P2", "P4")]
A_M, B_PPM = 0.003, 5.0


def planar_run(seed: int, noise: str, mode: str):
    rng = np.random.default_rng(seed)
    truth = {**PLAN_FIXED, **PLAN_FREE}
    pts = [{"name": n, "E": e + (0.0 if n in PLAN_FIXED else rng.normal(0, 0.5)), "N": nn + (0.0 if n in PLAN_FIXED else rng.normal(0, 0.5)),
            "fixed": n in PLAN_FIXED} for n, (e, nn) in truth.items()]
    obs = []
    for k, (a, b) in enumerate(PLAN_LINES):
        D = hypot(truth[a][0] - truth[b][0], truth[a][1] - truth[b][1])
        common = rng.normal(0, B_PPM * 1e-6 * D)
        for j, (f, t) in enumerate([(a, b), (a, b), (b, a), (b, a)]):
            scale = common if noise == "correlated" else rng.normal(0, B_PPM * 1e-6 * D)
            obs.append({"id": f"d{k}_{j}", "type": "distance", "from": f, "to": t, "value_m": D + rng.normal(0, A_M) + scale,
                        "a_m": A_M, "b_ppm": B_PPM})
    path = _tmp()
    save_project(path, {"name": "sim", "points": pts, "observations": obs})
    rep = {"individual": {"mode": "individual"}, "mean_indep": {"mode": "mean", "correlation": 0.0},
           "mean_scale": {"mode": "mean", "correlation": "scale"}}[mode]
    res = run_measured_adjustment(path, None, repeats=rep, force=True)
    errs = []
    for p in res["points"]:
        if p["fixed"]:
            continue
        te, tn = truth[p["name"]]
        errs += [((p["E"] - te) * 1000.0, p["sigma_E_mm_prior"]), ((p["N"] - tn) * 1000.0, p["sigma_N_mm_prior"])]
    return res["sigma0_hat"] ** 2 * res["dof"], res["dof"], errs


# ---------------------------------------------------------------------------------------------- levelling (往返)
LEV_N = 8
LEV_RHO = 0.5


def leveling_run(seed: int, noise: str, mode: str):
    rng = np.random.default_rng(seed)
    H = {f"L{i}": 100.0 + rng.uniform(-8, 8) for i in range(LEV_N)}
    H["L0"] = 100.0
    lines = [(f"L{i}", f"L{(i + 1) % LEV_N}") for i in range(LEV_N)] + [("L0", "L4"), ("L2", "L6"), ("L1", "L5"), ("L3", "L7")]
    pts = [{"name": n, "E": 100.0 * i, "N": 0.0, "fixed": False, "elevation_m": round(h, 1) if n != "L0" else h,
            "metadata": {"fixed_h": n == "L0"}} for i, (n, h) in enumerate(H.items())]
    obs = []
    for k, (a, b) in enumerate(lines):
        L = rng.uniform(0.5, 2.0)
        sig = 0.002 * sqrt(L)
        c = rng.normal()
        dh = H[b] - H[a]
        for j, (f, t, sgn) in enumerate([(a, b, 1), (b, a, -1)]):
            e = rng.normal()
            z = (sqrt(LEV_RHO) * c + sqrt(1 - LEV_RHO) * e) if noise == "correlated" else e
            obs.append({"id": f"l{k}_{j}", "type": "leveling", "from": f, "to": t, "value_m": sgn * (dh + sig * z),
                        "length_km": L, "sigma_per_km_mm": 2.0})
    path = _tmp()
    save_project(path, {"name": "sim", "points": pts, "observations": obs})
    rep = {"individual": {"mode": "individual"}, "mean_indep": {"mode": "mean", "correlation": 0.0},
           "mean_rho": {"mode": "mean", "correlation": LEV_RHO}}[mode]
    res = run_measured_adjustment(path, None, repeats=rep, force=True)
    errs = [((p["H"] - H[p["name"]]) * 1000.0, p["sigma_H_mm_prior"]) for p in res["points"] if not p["fixed"]]
    return res["sigma0_hat"] ** 2 * res["dof"], res["dof"], errs


# ---------------------------------------------------------------------------------------------- 对向三角高程
TRIG_PTS = {"A": (0.0, 0.0, 100.0), "B": (800.0, 0.0, 104.3), "C": (850.0, 700.0, 95.8), "D": (60.0, 760.0, 108.6), "E": (420.0, 380.0, 101.2)}
TRIG = {"sigma_zenith_arcsec": 1.0, "sigma_instrument_mm": 1.0, "sigma_target_mm": 1.0, "sigma_k": 0.10}
HI, HT = 1.50, 1.60


def _solve_zenith(S: float, dh_ground: float, h_from: float, hi: float, ht: float, k: float) -> float:
    lo, hi_z = 40.0, 140.0
    f = lambda z: slope_to_arc(S, radius_m=R, h_inst_m=h_from + hi, zenith_deg=z, refraction_k=k)["dh_m"] - ht + hi - dh_ground
    flo = f(lo)
    for _ in range(80):
        mid = 0.5 * (lo + hi_z)
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi_z = mid
    return 0.5 * (lo + hi_z)


def trig_run(seed: int, noise: str, mode: str):
    rng = np.random.default_rng(seed)
    names = list(TRIG_PTS)
    pts = [{"name": n, "E": e, "N": nn, "fixed": n in ("A", "B"), "elevation_m": h if n == "A" else round(h),
            "metadata": {"fixed_h": n == "A"}} for n, (e, nn, h) in TRIG_PTS.items()]
    obs = []
    sides = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
    for k, (a, b) in enumerate(sides):
        ea, na, ha = TRIG_PTS[a]
        eb, nb, hb = TRIG_PTS[b]
        D = hypot(eb - ea, nb - na)
        c = rng.normal()
        for j, (f, t) in enumerate([(a, b), (b, a)]):
            ef, nf, hf = TRIG_PTS[f]
            et, nt, ht_ = TRIG_PTS[t]
            dh = ht_ - hf
            S_true = hypot(D, dh)
            hi_true, ht_true = HI + rng.normal(0, 0.001), HT + rng.normal(0, 0.001)
            z_k = 1.0 * c if noise == "correlated" else rng.normal()
            k_true = 0.13 + TRIG["sigma_k"] * (z_k if noise == "correlated" else z_k)
            if noise == "correlated":  # common part c plus an independent part of the same total variance: gamma = 1 here
                k_true = 0.13 + TRIG["sigma_k"] * c
            z = _solve_zenith(S_true, dh, hf, hi_true, ht_true, k_true)
            sa = hypot(0.003, 2e-6 * S_true)
            S_obs = S_true + rng.normal(0, sa)
            z_obs = z + rng.normal(0, TRIG["sigma_zenith_arcsec"] / 3600.0)
            obs.append({"id": f"t{k}_{j}", "type": "distance", "from": f, "to": t, "value_m": D + rng.normal(0, sa),
                        "a_m": 0.003, "b_ppm": 2.0, "zenith_deg": z_obs, "hi_m": HI, "ht_m": HT,
                        "metadata": {"reduction": {"raw_value_m": S_obs}}})
    path = _tmp()
    save_project(path, {"name": "sim", "points": pts, "observations": obs})
    tr = dict(TRIG, refraction_k=0.13)
    rep = {"individual": {"mode": "individual", "families": ["trig"], "trig": dict(tr)},
           "mean_indep": {"mode": "mean", "families": ["trig"], "trig": dict(tr, k_correlation=0.0)},
           "mean_common": {"mode": "mean", "families": ["trig"], "trig": dict(tr, k_correlation=1.0)}}[mode]
    res = run_measured_adjustment(path, None, repeats=rep, force=True)
    comp = next(c for c in res["components"] if c.get("network_type") == "leveling")
    errs = [((p["H"] - TRIG_PTS[p["name"]][2]) * 1000.0, p["sigma_H_mm_prior"]) for p in comp["points"] if not p["fixed"]]
    return comp["sigma0_hat"] ** 2 * comp["dof"], comp["dof"], errs


EXPERIMENTS = {
    "planar_distance": (planar_run, ("individual", "mean_indep", "mean_scale"), ("correlated", "independent")),
    "leveling_roundtrip": (leveling_run, ("individual", "mean_indep", "mean_rho"), ("correlated", "independent")),
    "trig_reciprocal": (trig_run, ("individual", "mean_indep", "mean_common"), ("correlated", "independent")),
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="9301:9361")
    ap.add_argument("--only", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    lo, hi = (int(x) for x in args.seeds.split(":"))
    out = {"seeds": [lo, hi - 1], "experiments": {}}
    for name, (fn, modes, noises) in EXPERIMENTS.items():
        if args.only and name != args.only:
            continue
        out["experiments"][name] = {}
        for noise in noises:
            for mode in modes:
                runs = [fn(seed, noise, mode) for seed in range(lo, hi)]
                out["experiments"][name][f"{noise}/{mode}"] = _stats(runs)
                s = out["experiments"][name][f"{noise}/{mode}"]
                print(f"{name:20s} {noise:11s} {mode:12s} sigma0^2={s['sigma0_sq']:.3f}  cover95={s['coverage95']:.3f}  rms={s['rms_mm']:.2f} mm  "
                      f"(runs {s['n_runs']}, dof/run {s['dof_per_run']:.1f})", flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
