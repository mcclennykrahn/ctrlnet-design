"""Validate (a) the Studentized F test for unknown σ0 and (b) iterative whole-baseline snooping on synthetic networks.

    python scripts/validate_gnss_joint_extensions.py --first-seed 7001 --seeds 20 --snoop-seeds 10 --out result.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from ctrlnet.joint_validation import validate_snooping, validate_unknown_sigma


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--first-seed", type=int, default=7001)
    ap.add_argument("--seeds", type=int, default=20, help="networks for the F-test study")
    ap.add_argument("--trials", type=int, default=20000, help="noise draws per network (F-test study)")
    ap.add_argument("--snoop-seeds", type=int, default=10, help="networks for the snooping study (0 = skip)")
    ap.add_argument("--snoop-trials", type=int, default=200, help="noise draws per network (snooping study)")
    ap.add_argument("--alpha", type=float, default=0.001)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    t0 = time.time()
    seeds = range(a.first_seed, a.first_seed + a.seeds)
    f = validate_unknown_sigma(seeds, alpha=a.alpha, trials=a.trials)
    print(f"Studentized F test vs χ² test, α={a.alpha}, {a.seeds} networks × {a.trials} draws; true noise = scale·σ")
    for scale, rec in f["by_scale"].items():
        c, fr = rec["chi2"], rec["f"]
        print(f"  scale {scale}: false alarm χ² {c['rate']:.5f} (ratio {c['ratio']:.2f}, "
              f"{'covers' if c['covers_alpha'] else 'does NOT cover'} α) | F {fr['rate']:.5f} (ratio {fr['ratio']:.2f}, "
              f"{'covers' if fr['covers_alpha'] else 'does NOT cover'} α)")
        for k, d in rec["detection"].items():
            print(f"      error {k}·MDB(σ0 known, weakest direction): detection χ² {d['chi2']:.4f}, F {d['f']:.4f}")
    res = {"unknown_sigma": f}
    ok = f["by_scale"]["1.0"]["f"]["covers_alpha"] and all(r["f"]["covers_alpha"] for r in f["by_scale"].values())
    if a.snoop_seeds:
        sn = validate_snooping(range(a.first_seed, a.first_seed + a.snoop_seeds), alpha=a.alpha, trials=a.snoop_trials)
        res["snooping"] = sn
        print(f"\nIterative snooping, α={a.alpha}, {a.snoop_seeds} networks × {a.snoop_trials} draws: w (default) vs joint chi2 / f")
        for scale, rec in sn["by_scale"].items():
            print(f"  noise scale {scale}  — any removal without a blunder:")
            for m, v in rec["h0_any_removal"].items():
                print(f"      {m:<5} {v['rate']:.4f}  CI [{v['ci95'][0]:.4f}, {v['ci95'][1]:.4f}]")
            for k, dd in rec["ha"].items():
                print(f"    blunder {k}·MDB:")
                for m, d in dd.items():
                    print(f"      {m:<5} identified {d['identified']['rate']:.3f}  wrong {d['wrong']['rate']:.3f}  "
                          f"missed {d['missed']['rate']:.3f}")
    print(f"\nelapsed {time.time() - t0:.1f}s")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
