# product_helmert — EPSG Helmert 7/3-parameter datum transformation

## What
- `ctrlnet.helmert`, added to the module (the legacy radian first-order `forward/inverse/estimate` API is unchanged):
  - `Helmert` dataclass (m, ″, ppm) with the GN7-2 §4.2 model `V_T = M·R·(V_S − V_P) + V_P + T`.
    - Conventions: Position Vector (EPSG 1033/1037), Coordinate Frame (1032/1038), translations (1031).
    - Molodensky–Badekas pivot (1061/1063) and time-dependent rates/epoch (1053/1056).
    - Small-angle or exact compound rotation.
  - Reverse: `exact` (solves the model), `approximate` (EPSG sign flip), `transpose` (PROJ's inverse).
  - Covariance propagation, PROJ pipeline string, geodetic ↔ geocentric conversion, ENU rotation.
  - `estimate_transformation`:
    - 7p or 3p, PV or CF, small-angle or exact, optional centroid/xyz pivot, weights.
    - Gauss–Newton with an SVD solve; degenerate geometry is rejected.
    - Outputs σ̂0, parameter σ, correlation matrix, and 3-D plus ENU residuals.
- `ctrlnet.geodesy`: International 1924, Krassowsky, IAG-75, Bessel, Clarke 1866 and Airy ellipsoids, checked
  against PROJ.
- `ctrlnet.datum_transform`:
  - Common-points CSV (XYZ or lat/lon/h; `w` or `sigma_mm` weights) and a Markdown estimate report.
  - `transform_project` always writes a **new** project (never in place; dry_run preview):
    - Points go TM → geodetic → ECEF → Helmert → target ellipsoid → target TM.
    - Orthometric H is kept and ζ' = h' − H.
    - gnss3d dX/dY/dZ and their covariances are rotated and scaled.
    - Each run adds a `metadata.datum_transformations` audit record.
    - Projects holding grid-reduced observations get a warning when the CRS changes.
- CLI `ctrlnet helmert`:
  - `estimate` accepts a CSV (`--model 3p`, `--convention cf`, `--exact`, `--pivot centroid`, `--report md`); legacy
    JSON still works and gains an `epsg` block.
  - New `project` operation (`--params`, `--out`, `--reverse --method`, `--epoch`, `--target-crs`, `--dry-run`,
    `--overwrite`, `--rows`).
- API: `POST /api/helmert/estimate` and `POST /api/helmert/preview` (always a dry run; bad input → 422).
- Panel: "坐标基准转换（七参数 / 三参数）" block.
  - Inputs: CSV file or paste, model, convention, exact rotation, pivot.
  - Outputs: parameter/σ table, ENU residual table, md/json downloads, project preview (shifts; nothing written).
- Report: section "1.1 坐标基准转换记录" from the audit records.
- Docs: `docs/helmert.md`; `docs/reference.md` pointer.

## Validation (real numbers)
- IOGP GN7-2 (2019) worked examples (`tests/test_helmert_epsg.py`):
  - **1238 PV** (tZ 4.5 m, rZ 0.554″, dS 0.219 ppm): 3657660.7741 / 255778.4300 / 5201387.7491; PROJ is
    identical. Published values are 3657660.78 / 255778.43 / 5201387.75.
    - The published X is 6 mm off; computing M·(X − rZ·Y) by hand gives .774.
    - The CF form (rZ −0.554″) gives the same result.
  - **1031 geocentric translations**: 3771878.84 / 140349.83 / 5124421.30, exact.
  - **6276 time-dependent CF**:
    - Forward: −3789470.00416 / 4841770.68645 / −1690895.10802; published −3789470.004 / 4841770.686 /
      −1690895.108. The reverse matches too.
    - GN prints δrZ 1.5551 in the worked rZ' line, but its table and result use 1.1551.
  - **1771 MB CF La Canoa → REGVEN**:
    - Step 3 gives 2550138.4553 / −5749799.8703 / 1054530.8150; published 2550138.46 / −5749799.87 / 1054530.82.
    - Step 4 gives h 180.514; published 180.51.
- PROJ 9.8.1 / pyproj 3.8.0 (validation venv only):
  - Coverage: 28 parameter sets, 224 points (typical and large × PV/CF × small-angle/exact, time-dependent, MB).
  - Forward agrees to ≤ 1.9e-9 m; our transpose reverse matches PROJ's inverse to ≤ 3.7e-9 m.
  - The exact reverse round-trips to ≤ 1.9e-9 m.
  - For the small-angle R, the transpose reverse differs from the exact one by r²|V|: 2.6e-5 m on example 1238
    (asserted).
- Estimation:
  - Noise-free recovery (PV/CF, exact or small-angle, with or without pivot): σ̂0 ≤ 7.4e-10 m, recovered in
    3 iterations after the stop rule was relaxed to 1e-7.
  - 12 points with 5 mm noise:
    - σ̂0 4.2 mm; all parameters within 1.6σ.
    - Translation–rotation correlation 0.92 without a pivot vs 5e-8 with the centroid pivot.
    - Translation σ 13 mm → 1.2 mm.
  - 3p equals the mean shift.
- Browser e2e (`run_helmert_panel` on the CGCS2000 reduction project):
  - 6 seeded common points, CF parameters, 3 mm noise.
  - Panel estimate: σ̂0 2.88 mm, dof 11, max |p − true|/σ 1.78 (e.g. tX −11.917 ± 0.327 vs −12.5; rZ 2.0806 ±
    0.0110″ vs 2.1).
  - Preview: 4 points, max horizontal shift 101.743 m, "未写入工程".
- pytest: 1551 passed, 3 skipped, 2 xfailed. e2e: exit 0 (5 projects + Helmert panel).

## Self-review / re-review
- Fixes made during review:
  - The Gauss–Newton stop rule of 1e-10 was below floating-point noise (10 iterations); it is now 1e-7 (m/″/ppm),
    giving 3 iterations.
  - Two test expectations corrected: the transpose-reverse bound, and the pivot correlation (0.92 measured).
  - Panel CSS: the select overflowed the panel and the links had low contrast.
- Checked and kept:
  - The GNSS reverse matrix per method: inv(MR), negated parameters, (MR)ᵀ/M².
  - `transform_project` refuses in-place writes and refuses to overwrite without `--overwrite`.
  - API preview cannot write.
  - Point/partial errors abort before any write.
- Reviews are my own self-review and re-review; no independent AI reviewer.

## Limits
- No built-in EPSG parameter database; parameters come from the user or are estimated. No grid shifts (NTv2).
- Source coordinates in estimation are treated as exact; no correlated common-point weights; no automatic
  blunder rejection.
- A LOCAL (non-TM) target keeps E/N and transforms only geodetic/ECEF metadata.
- Pre-existing: a project with zero observations cannot load the dashboard.
