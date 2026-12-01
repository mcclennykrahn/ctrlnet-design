# Combined (hybrid) adjustment: planar + levelling + 3-D GNSS in one solution

`--model hybrid` (CLI), `model=hybrid` (API) or 模型 **联合（平面+水准+GNSS）** in the web panel adjusts
all observation types of a project scenario **simultaneously** instead of one network type at a time
(`separate`, the default). Engine: `ctrlnet.hybrid`.

## Model

Unknowns per point: transverse-Mercator grid `E`, `N` (points in planar or GNSS observations) and
ellipsoidal height `h` (points in levelling or GNSS observations); one orientation unknown per direction
station; and a height-anomaly model so that the levelled (normal) height is `H = h − ζ(E, N)`:

| `zeta` | ζ | unknowns |
|---|---|---|
| `none` (default) | 0 | – |
| `given` | per-point `zeta_m` from the points file (column `zeta_m`/`zeta`/`height_anomaly`/`高程异常`) | – |
| `constant` | ζ0 | 1 |
| `plane` | ζ0 + a·(E−E0)/km + b·(N−N0)/km, centred on the mean point | 3 |

Observation equations: distances/angles/azimuths/directions are **grid** quantities of (E, N) (reduce
field distances to the grid first); levelling `dh = H(to) − H(from)`; GNSS `ΔX = X(to) − X(from)` with
`X = ecef(TM⁻¹(E, N), h)` and the full 3×3 covariance. A TM CRS (UTM `EPSG:326xx/327xx` or CGCS2000 3° zone)
is required when GNSS baselines are present.

Datum: planar `fixed` → E/N known; `fixed_3d` → E/N/h known (from the point's ECEF; also planar-fixed);
`fixed_h` → pseudo-observation `h − ζ = H` with σ = 1e-6 m (excluded from tests and tables, not counted
in the degrees of freedom). Gauss-Newton; χ² global test (upper tail, α = 0.05); iterative Baarda w data
snooping (σ0 known, α = 0.001, critical 3.29; a GNSS baseline is removed as a whole, the snooping history
names the X/Y/Z component). When the largest |w| is shared by several observations (e.g. two levelling
runs in series) the blunder cannot be localised; the history lists them in `tied_with` and the report /
panel say so. Only `test=w` and `robust=none` are supported in hybrid mode (others return 422).

Why combine: the networks share points. GNSS fixes E/N/h, levelling fixes H, so ζ becomes estimable and
heights gain strength from both — on the synthetic network below σH of P4/P5/P6 drops from
2.524/1.863/2.834 mm (levelling alone) to 2.234/1.677/2.650 mm. Planar parts that are rank-deficient on
their own (one fixed point and no azimuth) are oriented by the GNSS baselines; `separate` mode refuses them.

## Use

```bash
ctrlnet adjust --project proj.sqlite --measured --model hybrid --zeta plane --format md --out r.md
ctrlnet adjust --project proj.sqlite --measured --model hybrid --zeta plane --format dxf --out r.dxf  # also csv / obs-csv / geojson
curl '127.0.0.1:8765/api/adjust/measured?scenario=base&model=hybrid&zeta=plane&format=json'
```

Output: per point E, N, h, ζ, H, X/Y/Z with a priori and a posteriori σE/σN/σh/σH; ζ parameters with σ;
per observation residual (mm, ″, or mm X/Y/Z), w, redundancy r_i, status; dof, σ̂0, global tests before
and after snooping.

## Verification (tests/test_hybrid.py)

- Ghilani & Wolf §17.8 GPS network projected to UTM 16N and solved by the hybrid engine reproduces the
  ECEF engine to 1.9e-9 m, dof 27, σ̂0² 0.613522.
- Uncoupled projects (levelling only; Ghilani 16.2 planar + Ex. 12.1 levelling) equal the separate
  adjustments: coordinates ≤ 1e-13, dof 15 = 12 + 3, vᵀPv 1.4921 + 1.2721 = 2.7642.
- Synthetic UTM 50N network (6 points, 4 distances, 8 angles, 6 levelling runs, 7 baselines, ζ plane
  −8.0 m, 0.020, −0.015 m/km): exact observations recover truth to 1.9e-9 m and ζ exactly (dof 19).
  300 noisy Monte-Carlo runs: mean σ̂0² 0.982 (expected 1 ± 0.019), χ² rejections 14/300 (≈15 expected),
  empirical sd of P6 H 2.585 mm vs a-priori 2.650 mm, P4 E/N 3.134/4.029 vs 3.119/3.960 mm.
- Blunders found in the first snooping round: levelling L34 +30 mm (w 7.04), baseline G45 +60 mm
  (w 7.38, Z component), angle A643 +15″ (w 8.85). L46/L65 (in series) give identical w 4.645 and are
  reported as inseparable.
- Store/API result equals the direct engine call to 6e-9 m; browser e2e
  (`scripts/test_network_projects_e2e.py`, project `hybrid`).

## Design (pre-analysis) of the combined system

`ctrlnet adjust --project p.sqlite --model hybrid --zeta plane [--format md]` (no `--measured`), API
`GET /api/design/hybrid?scenario=&zeta=&format=json|md`, the panel button **联合设计精度**, and report §5
(subsection 联合设计精度 when the report uses `--measured-model hybrid`) give the a-priori precision and
reliability of the same joint system — observed values are not needed (they are synthesised from the
approximate coordinates, so misclosures are zero). Output: σE/σN/mp and the 95 % error ellipse, σh/σH, σ of
the ζ parameters; per observation σ, redundancy r_i and MDB = sqrt(λ0) / sqrt((P Qv P)_ii) with λ0 = 7.849
(α 0.05, power 0.80; per X/Y/Z component for baselines); summary maxima, min r_i, trace(R) = dof.

Verification (tests/test_hybrid_design.py):

- Synthetic network without any values: dof 19, trace(R) 19, equals the a-priori σ of the measured adjustment
  on exact observations (≤ 1.7e-7 mm), r_i ≤ 3e-8, ζ σ rel. 1e-6. Max mp 7.43 mm, max σH 2.65 mm, min r_i
  0.202; max MDB distance 31.8 mm, angle 5.7″, levelling 15.9 mm (L46 = L65, in series), GNSS 24.9 mm.
- Levelling and planar+levelling projects equal the per-type designs: σH ≤ 2e-7 mm, r_i ≤ 1e-12, MDB rel. 1e-9,
  planar σE/σN ≤ 1e-9 mm (an azimuth with r = 0 has no MDB in both).
- Ghilani §17.8 on UTM 16N equals the ECEF baseline design: dof 27, r_xyz ≤ 1e-12, MDB rel. 1e-9, min r 0.446,
  σh vs σU ≤ 0.0002 mm.

Limits: no robust estimation; ζ models are limited to the four above (no geoid grid); the map and header
statistics still show the per-type design.
