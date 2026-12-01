# product_helmert_robust — Helmert estimation: outlier detection and source-coordinate errors

## What
- `ctrlnet.helmert.estimate_transformation`:
  - One Gauss–Helmert iteration with an analytic Jacobian. Translation columns are I; rotation and scale
    columns are ∂(M·R)/∂p on the 3×3 matrix times (V − V_P). The old 1e-3 m finite differences on 6e6 m
    coordinates left ~1e-7″ of noise.
  - Without `src_weights` it is exactly the previous Gauss–Markov solution; all earlier tests pass unchanged.
  - **`src_weights`**: symmetric / weighted total least-squares adjustment.
    - Condition T(ŝ) − t̂ = 0, M = J Q_s Jᵀ + Q_t per point.
    - Source and target corrections are reported.
  - **Outlier statistics** per component: e = t − T(s) with Q_ee = M − A N⁻¹ Aᵀ.
    - Baarda w (σ0 = 1, `sigma_known`, critical N(1 − α/2), 3.29 at α = 0.001), plus a global χ² test.
    - Pope τ (σ̂0, critical from the τ distribution), reusing `robust.tau_critical`.
    - Redundancy numbers r_i.
- `snoop_transformation`:
  - Iteratively removes the common point with the largest statistic above the critical value.
  - Stops when nothing exceeds it, or before redundancy would drop below 1 or too few points remain.
  - Lists the removed points: round, component, statistic, critical value, residual, and misfit under the final
    parameters.
- CSV: source weights `ws` / `sigma_s_mm`; target `w` / `sigma_mm` / `sigma_t_mm`. A column filled in only some
  rows is an error.
- `estimate_from_text`: `symmetric`, `src_sigma_mm`, `dst_sigma_mm`, `snoop`, `alpha`, `sigma_known`
  (default: σ given in mm). Notes are added when source weights are missing or ignored.
- **Bug found and fixed:** with absolute weights (σ in mm) σ̂0 is a dimensionless variance factor, but it was
  printed as "σ0 = 979.58 mm". This also affected the `sigma_mm` column in 13335a4. Now `sigma0_mm` is null,
  `variance_factor` is set, and the Markdown and panel say "无量纲，验前 1".
- Markdown: model line, test line, global χ² line, removed-points table, max|w| or |τ| and r_min per point,
  source/target correction table.
- CLI: `ctrlnet helmert estimate x.csv --symmetric --src-sigma-mm --dst-sigma-mm --snoop --alpha
  --sigma-known|--sigma-unknown`; the JSON path accepts `src_weights`.
- API: the same options on `POST /api/helmert/estimate`; bad values return 422.
- Panel:
  - Inputs: target σ, "源坐标含误差（对称平差 / WTLS）", source σ, "粗差探测并剔除", α.
  - Outputs: a max|w| / max|τ| column with ⚠ rows, a removed-points line, and status with σ̂0 / χ² result.
- Docs: `docs/helmert.md`, sections on symmetric adjustment, data snooping and validation.

## Validation (real numbers)
- **Published WTLS example**: Zeng et al. 2020, Earth Planets Space 72:53, Tables 8–12; Grafarend–Awange data,
  control points 3/4/5/7, equal weights both sides. CF exact, 3 iterations:

  | Quantity | ctrlnet | Published |
  |---|---|---|
  | θx / θy / θz | −1.10952684 / 0.92033888 / 1.07987046″ | −1.109526838 / 0.920338884 / 1.079870444″ |
  | λ | 1 + 6.26038e-6 | 1.0000062604 |
  | t | 639.36018 / 72.49207 / 412.23630 m | 639.3602 / 72.4921 / 412.2363 m |
  | σ | 0.0579705543 m | 0.0579705587 m |
  | σ(scale) | 0.82648 ppm | 0.8265e-6 |
  | σ(rotations) | 0.2450 / 0.2674 / 0.2140″ | 2 × Gibbs σ = 0.2450 / 0.2674 / 0.2140″ |
  | σ(t) at centroid (MB pivot) | 0.0270 m | ±0.0270 |
  | Source/target corrections | = Table 12 within 0.05 mm (sign: Table 12 is observed − true) | — |

  The σ difference of 4.4e-9 m (7.6e-8 relative) is at the double-precision rounding level of 4e6 m coordinates.
- **Monte Carlo**, 8 points, 10 mm noise on both sides, 500 runs: symmetric E[σ̂0²] = 1.0035; ignoring the
  source errors gives 2.007 (theory 2). Parameter z std 1.00–1.05; 95 % coverage 0.93–0.96. The test uses
  200 runs.
- **Data snooping**, 12 points, σ 5 mm, α = 0.001, 1000 runs each:

  | Test | Clean runs with any removal | 10σ blunder detected | Only the blunder point removed |
  |---|---|---|---|
  | w | 23 / 1000 | 1000 / 1000 | 976 |
  | τ | 38 / 1000 | 1000 / 1000 | 957 |

  36 tests run per estimate; treating them as independent gives about 3.5 % expected.
- **Real data**, Grafarend–Awange 7 points, relative weights: max |τ| 2.01 < τ_c 2.845, nothing removed.
- **Reversibility**: forward and backward symmetric estimates are mutual inverses within 1e-7 m (dev run
  1.9e-9 m), with equal σ̂0.
- **e2e panel**: 6 points, H3 + 80 mm in X, σ_t 3 mm, σ_s 1 mm, symmetric + snooping.
  - Exactly H3 is removed: w = 18.66 vs 3.29, misfit 78.4 mm under the final parameters.
  - Afterwards: σ̂0 = 0.980, χ² test passes, max z vs truth 2.01.
- pytest: see the delivery record. e2e: exit 0.

## Self-review / re-review
- The Gauss–Helmert formulas were checked term by term against the Gauss–Markov limit
  (`src_weights → ∞` and `None` give the same parameters to 1e-6 and the same σ0 to 1e-8).
- Whitening uses the Cholesky factor of M⁻¹, so the SVD degeneracy check works unchanged.
- The stop rule is 1e-7 (m/″/ppm): rounding of 6e6 m coordinates is ~1e-9 m, so 1e-9 never triggers.
- Snooping removes whole points, judged on the worst component. The per-component tests are correlated and
  there is no multiple-testing correction; this is stated in the docs.
- Reviews are my own self-review and re-review; no independent AI reviewer.
