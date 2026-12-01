# product_hybrid_adjustment — combined planar + levelling + 3-D GNSS adjustment

Engine `ctrlnet.hybrid`; wired into `run_measured_adjustment(model="hybrid", zeta=…)`, CLI `--model/--zeta`,
API `model=&zeta=`, web panel (模型 / 高程异常 selects, section 联合平差), Markdown report and csv / obs-csv /
geojson / dxf exports. Model and validation: docs/hybrid_adjustment.md.

## Real numbers (tests/test_hybrid.py, 12 tests)
- §17.8 GPS network on UTM 16N vs ECEF engine: ≤ 1.9e-9 m, dof 27, σ̂0² 0.613522.
- Uncoupled projects = separate adjustment: coords ≤ 1e-13, dof 15 = 12 + 3, vᵀPv 1.4921 + 1.2721 = 2.7642.
- Synthetic UTM 50N network, exact observations: truth to 1.9e-9 m, ζ exact, dof 19.
- 300 Monte-Carlo runs: mean σ̂0² 0.982 (1 ± 0.019), χ² rejections 14/300, P6 H sd 2.585 vs 2.650 mm,
  P4 E/N 3.134/4.029 vs 3.119/3.960 mm.
- Blunders, round 1: L34 +30 mm w 7.04; G45 +60 mm w 7.38 (Z); A643 +15″ w 8.85. L46/L65 in series:
  identical w 4.645, reported as inseparable (`tied_with`, report + panel note).
- Coupling: σH P4/P5/P6 2.234/1.677/2.650 mm vs 2.524/1.863/2.834 mm levelling-only.
- Store/API = direct engine to 6e-9 m; robust/tau → 422; zeta=given without zeta_m → 422.

## Browser e2e (scripts/test_network_projects_e2e.py, project `hybrid`, seed 7, L34 +30 mm)
χ² 61.23 > 30.14 rejected → L34 removed → χ² 11.71 < 28.87, dof 18, σ̂0 0.807, ζ0 −7.9981 ± 0.0023 m,
slopes 0.0196 ± 0.0005 / −0.0160 ± 0.0006 m/km, max σH 2.8 mm, max σE/σN 4.4 mm; 21 design rows;
map 4 distance / 8 angle / 6 levelling / 7 GNSS lines, P1 fixed; header 最大 σ3D 7.86 mm, mp 无法计算.

## Review fixes
- Self-review: e2e read `components` (absent in hybrid results) → `.get`.
- Re-review: store-path vs direct-path picked different runs (L46 vs L65) for the same blunder — a genuine
  tie (series runs), resolved by row order. Now reported explicitly; tests use a separable run.
- fixed_3d points were not shown as control points on the map in planar networks → fixed.
- Design header showed "mp 0.00" when the planar design is rank-deficient → "mp 无法计算".

## Limits
No hybrid design pre-analysis (design stays per type; planar without own datum → component_errors.planar);
Baarda w only, no robust; ζ none/given/constant/plane only (no geoid grid); planar observations must be grid-reduced.
