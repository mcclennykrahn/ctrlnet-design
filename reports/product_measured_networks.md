# Review: measured-mode levelling and 3-D GNSS baseline adjustment

## Scope
- `src/ctrlnet/measured_networks.py`: `adjust_leveling_measured`, `adjust_gnss3d_measured`,
  `adjust_network_measured`, `load_network_input` (JSON, or points CSV + observations CSV),
  `network_report_markdown`.
- CLI `ctrlnet network FILE [OBS.csv] [--type leveling|gnss3d] [--test w|tau] [--alpha]
  [--max-remove] [--format json|md] [--out]`.
- Reference data: `data/reference/ghilani_example_12_1.json`, `data/reference/ghilani_section_17_8_gps.json`
  (each holds input, the published values, the page citations and the differences).
- `tests/test_measured_networks.py` (14 tests). README §7.3.
- Not in scope: SQLite projects still cannot store levelling or 3-D GNSS observations, so the
  web panel and `ctrlnet adjust --measured` stay planar. This uses standalone files.

## Method
- Levelling reuses `ctrlnet.robust` (`kind='leveling'`): the same estimator, χ² test and snooping as
  the simulated levelling networks. The heights are cross-checked against `leveling.solve_leveling`
  (agreement 1e-9 m from 440 m starting values).
- GNSS uses a linear Gauss-Markov model with block weights Σ⁻¹ (full 3×3 per baseline) and fixed
  control. Per-component w_i = (Pv)_i/√(PQvP)_ii (τ = w/σ̂0). The baseline holding max |stat| > critical
  is removed whole, and the network is re-adjusted (default limit: max(1, dof/3) baselines). If removing
  it would disconnect a point, snooping stops and the statistic is reported as flagged. Components with
  r < 1e-6 (e.g. a spur baseline) are untestable (statistic null).

## Validation (Ghilani & Wolf, Adjustment Computations, 4th ed., Wiley 2006)
| Quantity | Book | ctrlnet | Diff |
|---|---|---|---|
| Ex. 12.1 H_B / H_C / H_D (m) | 448.1087 / 453.4685 / 444.9436 | 448.10871 / 453.46847 / 444.94361 | ≤ 0.03 mm |
| Ex. 12.1 residuals (6) | ±0.1 mm print | negated sign convention | ≤ 0.044 mm |
| Ex. 12.1 VᵀWV | 1.26976 | 1.27212 | +0.19 % |
| Ex. 12.1 S0 | ±0.6575 | 0.6512 | book inconsistent: √(1.26976/3)=0.6506 |
| §17.8 reference variance / dof | 0.6135 / 27 | 0.6135 / 27 (σ̂0 0.7833, book So ±0.78) | exact at print |
| §17.8 C,E,D,F XYZ (12 values) | 5 decimals | same | ≤ 0.005 mm |
| §17.8 σX,σY,σZ (12 values) | 4 decimals | identical when rounded | 0 |
| §17.8 residuals (39 components) | 5 decimals | negated sign convention | ≤ 0.005 mm |

Honest differences:
1. Example 12.1's printed S0 (0.6575) doesn't follow from its own VᵀWV (√(1.26976/3) = 0.6506). The book's
   rounded residuals give VᵀWV = 1.27232, and ctrlnet's full precision gives 1.27212. The test therefore
   bounds |S0 − 0.6575| < 0.01 and checks 1.27212 exactly.
2. §17.8 FA ΔZ: Table 17.1 (p. 323) and Table 17.3 (p. 324) print −4355.9062. The adjustment input
   (p. 330) and output (p. 331) use −4355.8962. Only the latter reproduces 0.6135; the table value gives
   0.5005 (test `test_gnss_table_17_1_fa_dz_is_a_misprint`).
3. Residual sign: the book uses V = AX − L, ctrlnet uses observed − adjusted (as in the planar measured mode).

## Blunder behaviour (synthetic, on the book networks)
- GPS +80 mm on DE ΔZ: initial χ² 40.56 > 40.11 (fails). w 4.90 / τ 4.00 on DE-Z, so DE is removed; dof 24,
  and the final test passes. +80 mm FC ΔY and +150 mm AC ΔX are also isolated, even though the global
  test passed (χ² 35.9 / 35.7).
- Levelling +30 mm on CD: w removes CD (w 4.80). τ cannot reject anything, because at r = 3 |τ| ≤ √3 = 1.73
  is below the τ critical value. This is a property of the test, documented and asserted.

## Self-review fixes
- Components with zero redundancy produced noise statistics (one was 8.0, a potential false removal).
  They are now masked as untestable.
- Duplicate observation/baseline IDs are rejected, because removal is mapped by ID.
- Ruff F822: `app` was listed in `ctrlnet/webmap/app.py.__all__` but is now lazy. It is removed from
  `__all__`, so a star-import does not build it either; the test is extended.
