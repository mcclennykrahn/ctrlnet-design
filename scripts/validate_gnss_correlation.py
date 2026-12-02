#!/usr/bin/env python3
"""Run the ignore-vs-model cross-baseline correlation Monte-Carlo (see ctrlnet.corr_validation) and write JSON."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ctrlnet.corr_validation import validate_correlation  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seeds", default="8101-8124", help="a-b range or comma list of network seeds")
    ap.add_argument("--trials", type=int, default=2000)
    ap.add_argument("--alpha", type=float, default=0.01)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if "-" in a.seeds:
        lo, hi = a.seeds.split("-")
        seeds = list(range(int(lo), int(hi) + 1))
    else:
        seeds = [int(x) for x in a.seeds.split(",")]
    res = validate_correlation(seeds, trials=a.trials, alpha=a.alpha)
    a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for truth, d in res["by_truth"].items():
        print(f"== 真实噪声：{truth}")
        for m, v in d["procedures"].items():
            print(f"  {m:6s} σ0²={v['s02']['mean']:.3f} 全局拒绝率={v['global_reject_5pct']['mean']:.3f} "
                  f"95%覆盖={v['cover95_all_coords']['mean']:.3f} RMS={v['rmse_mm']['mean']:.3f}mm "
                  f"误报(基线)={v['fa_baseline']['mean']:.4f} 误报(时段)={v['fa_session']['mean']:.4f}")
        for k, dd in d["detection_rate"].items():
            print(f"  检出率 k={k}: " + "; ".join(f"{m} 基线 {x['baseline']['mean']:.3f} 时段 {x['session']['mean']:.3f}" for m, x in dd.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
