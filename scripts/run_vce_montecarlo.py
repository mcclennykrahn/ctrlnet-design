"""Monte-Carlo recovery of known variance factors by the hybrid adjustment (tests/vce_fixtures.py network).

For each seed the synthetic 4 x 4 network (distances, angles, levelling, GNSS baselines; nominal sigmas fixed) is
drawn with true variance factors distance 4, angle 0.25, levelling 2.25, GNSS 1, i.e. the a priori precision is wrong
for three of the four groups, and adjusted with ``vce``.  Prints / writes mean, median, standard deviation, relative
bias and the coverage of the 95 % interval of the factors.

    OMP_NUM_THREADS=1 python scripts/run_vce_montecarlo.py --seeds 100 --out mc.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from mixed_fixtures import HYB_CRS  # noqa: E402
from vce_fixtures import TRUE_FACTORS, vce_network  # noqa: E402
from ctrlnet.hybrid import adjust_hybrid  # noqa: E402


def run(method: str, seeds: int, first: int, reference=None, max_remove=None, label=""):
    est = {g: [] for g in TRUE_FACTORS}
    cover = {g: 0 for g in TRUE_FACTORS}
    removed, iters, unconv = [], [], 0
    for s in range(first, first + seeds):
        pts, rows = vce_network(s)
        r = adjust_hybrid(pts, rows, crs=HYB_CRS, vce=method, max_remove=max_remove,
                          vce_params={"reference": reference} if reference else None)
        v = r["vce"]
        unconv += int(not v["converged"])
        removed.append(len(r["snooping"]["removed"]))
        iters.append(v["iterations"])
        for g in v["groups"]:
            est[g["group"]].append(g["factor"])
            iv = g.get("factor_interval")
            cover[g["group"]] += int(iv is not None and iv["lower"] <= TRUE_FACTORS[g["group"]] <= iv["upper"])
    out = {"label": label or method, "method": method, "reference": reference, "max_remove": max_remove, "seeds": seeds,
           "not_converged": unconv, "mean_removed_obs": float(np.mean(removed)), "mean_iterations": float(np.mean(iters)),
           "groups": {}}
    for g, v in est.items():
        a = np.array(v)
        out["groups"][g] = {"true": TRUE_FACTORS[g], "mean": float(a.mean()), "median": float(np.median(a)),
                            "sd": float(a.std(ddof=1)), "rel_bias": float(a.mean() / TRUE_FACTORS[g] - 1.0),
                            "se_mean": float(a.std(ddof=1) / np.sqrt(len(a))), "coverage95": cover[g] / len(a)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=100)
    ap.add_argument("--first", type=int, default=5000)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    runs = [run("helmert", args.seeds, args.first, label="helmert (Baarda rounds on)"),
            run("forstner", args.seeds, args.first, label="forstner (Baarda rounds on)"),
            run("helmert", args.seeds, args.first, max_remove=0, label="helmert, no Baarda removal"),
            run("helmert", args.seeds, args.first, reference="gnss3d", label="helmert, reference gnss3d")]
    for r in runs:
        print(f"== {r['label']}: {r['seeds']} seeds, not converged {r['not_converged']}, mean removed {r['mean_removed_obs']:.2f}")
        for g, d in r["groups"].items():
            print(f"  {g:9s} true {d['true']:5.2f}  mean {d['mean']:6.3f} (se {d['se_mean']:.3f})  median {d['median']:6.3f}  "
                  f"sd {d['sd']:.3f}  bias {100 * d['rel_bias']:+5.1f}%  cover95 {100 * d['coverage95']:.0f}%")
    if args.out:
        args.out.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
