"""Validate the whole-baseline (q-dimensional) test on synthetic 3-D GNSS networks and print / save the result.

    python scripts/validate_gnss_baseline_q.py --seeds 10 --out result.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from ctrlnet.joint_validation import lambda_table_comparison, validate


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seeds", type=int, default=10, help="number of random networks / noise seeds (default 10)")
    ap.add_argument("--first-seed", type=int, default=1)
    ap.add_argument("--alpha", type=float, default=0.001)
    ap.add_argument("--power", type=float, default=0.80)
    ap.add_argument("--trials-h0", type=int, default=20000)
    ap.add_argument("--trials-ha", type=int, default=4000)
    ap.add_argument("--out", default=None, help="write the full JSON result here")
    a = ap.parse_args(argv)
    t0 = time.time()
    tables = lambda_table_comparison()
    print(f"λ0 / α_q table comparison: {sum(r['ok'] for r in tables['rows'])}/{len(tables['rows'])} within tolerance")
    for r in tables["rows"]:
        print(f"  q={r['q']:>2} {r['what']:<42} ref {r['reference']:<7} numeric {r['numeric']:.4f}  "
              f"{'OK' if r['ok'] else 'FAIL'}  [{r['source']}]")
    res = validate(range(a.first_seed, a.first_seed + a.seeds), alpha=a.alpha, power=a.power,
                   trials_h0=a.trials_h0, trials_ha=a.trials_ha)
    print(f"\nFalse alarm (no error injected), {a.seeds} networks × {a.trials_h0} trials per baseline:")
    for k, v in res["false_alarm"].items():
        print(f"  α={v['alpha']:<6} T_q rate {v['rate']:.5f} ({v['events']}/{v['tests']}), ratio {v['ratio']:.3f}, "
              f"95% CI [{v['ci95'][0]:.5f}, {v['ci95'][1]:.5f}] {'covers α' if v['covers_alpha'] else 'DOES NOT cover α'}; "
              f"component max|w| family rate {v['w_max_family_rate']:.5f}")
    print(f"\nDetection of whole-baseline gross errors k·MDB(d), α={a.alpha}, power {a.power}:")
    for k, v in res["detection"].items():
        print(f"  k={v['k']}: empirical {v['detect_rate']:.4f}, theory {v['theory_power']:.4f}, "
              f"max|z| {v['max_abs_z']:.2f}, within 3σ {v['share_within_3_sigma']:.3f} of {v['cases']} cases; "
              f"component max|w| {v['w_max_detect_rate']:.4f}")
        for d, dv in v.get("by_direction", {}).items():
            print(f"      {d:<10} T_q {dv['detect_rate']:.4f} (theory {dv['theory_power']:.4f}) | max|w| {dv['w_max_detect_rate']:.4f}")
    print(f"\nelapsed {time.time() - t0:.1f}s")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"tables": tables, "validation": res}, fh, ensure_ascii=False, indent=1)
    ok = tables["all_ok"] and all(v["covers_alpha"] for v in res["false_alarm"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
