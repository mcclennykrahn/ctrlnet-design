# product_hybrid_design — design pre-analysis of the combined planar + levelling + 3-D GNSS system

`ctrlnet.hybrid.design_hybrid`: same model, datum and stochastic model as the hybrid adjustment; values not needed
(synthesised from approximate coordinates). σE/σN/mp, 95 % ellipse, σh/σH, ζ σ; r_i and MDB = √λ0/√(PQvP)_ii
(λ0 7.849), per X/Y/Z for baselines. Cached via `run_hybrid_design`; CLI `ctrlnet adjust --model hybrid [--zeta]
[--format md]` (no --measured); API `/api/design/hybrid`; panel button 联合设计精度; report §5 subsection when the
report uses `--measured-model hybrid` (PDF included).

Real numbers (tests/test_hybrid_design.py, 6 tests):
- synthetic network, no values: dof 19, trace(R) 19; = measured a-priori σ on exact data ≤ 1.7e-7 mm, r_i ≤ 3e-8,
  ζ σ rel 1e-6; max mp 7.43 mm, max σH 2.65 mm, min r_i 0.202; max MDB distance 31.8 mm, angle 5.7″, levelling
  15.9 mm (L46 = L65, series), GNSS 24.9 mm.
- levelling / planar+levelling projects = per-type designs: σH ≤ 2e-7 mm, r_i ≤ 1e-12 (levelling 1e-16), MDB rel 1e-9,
  planar σE/σN ≤ 4e-15 mm; AZ-QR r = 0 → no MDB in both.
- Ghilani §17.8 on UTM 16N = ECEF baseline design: dof 27, r_xyz 3e-16, MDB 1e-14, min r 0.446, σh vs σU ≤ 0.0002 mm.
Browser e2e: panel design dof 19, min r 0.202, 21 rows, L46 MDB 15.9 mm, MD link; hybrid PDF 11 pages with the
§5 subsection. pytest 1420 passed, 3 skipped, 2 xfailed.

Review: self-review found the panel table clipping its MDB column (baselines now show worst component, X/Y/Z in
tooltip) and fixed-H points shown as σH 0.00 (now 固定); re-review found the planar-design MDB None case
(AZ-QR, r = 0) needed handling in the comparison test. Limits: map/header statistics still show per-type design.
