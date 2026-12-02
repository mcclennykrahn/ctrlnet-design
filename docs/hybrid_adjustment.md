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
| `grid` | bilinear value of the imported geoid / height-anomaly grid at the point's lat/lon (TM inverse of the current E/N) | – |
| `grid_offset` | grid value + ζ0 (datum offset between the grid and the local levelling datum) | 1 |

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
panel say so. Only `test=w` is supported in hybrid mode (`tau` returns 422). Robust estimation (`robust=igg3|huber`) is optional and
reported next to the least-squares / Baarda result, see [Robust estimation](#robust-estimation-igg-iii--huber).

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

## Geoid / height-anomaly grids (`zeta=grid`, `grid_offset`)

```bash
ctrlnet geoid import us_nga_egm96_15.tif --project p.sqlite [--format auto|gtx|isg|asc|tif] [--margin 0.1]
ctrlnet geoid show  --project p.sqlite        # stored grid + ζ at every project point
ctrlnet geoid clear --project p.sqlite
ctrlnet adjust --project p.sqlite --measured --model hybrid --zeta grid --format md
```

Formats (`ctrlnet.geoidgrid`): **GTX** (NOAA/PROJ binary, nodata −88.8888), **ISG 2.0** (International Service
for the Geoid text format; deg or dms, node or cell bounds, any row order, sparse `lat, lon, N` listings on a
regular lattice, feet), **ESRI ASCII grid** (`xllcorner`/`xllcenter`, `cellsize` or `dx`/`dy`), **GeoTIFF**
(needs rasterio, the `terrain` extra). The grid is cropped to the project points ± margin and embedded in the
project file (`projects.metadata.geoid`, float64, zlib); every point must be interpolable. Interpolation is
bilinear between nodes, with longitude wrap for global grids; there is no extrapolation, and a cell touching a
nodata node is an error. The grid goes into the snapshot payload of levelling / GNSS scenarios only while it is
imported, so importing, replacing or clearing it changes their hash (cached results recompute). Projects without
a grid keep their old hash. The panel has an import block (高程异常格网) and two more ζ options. The API is
`GET/POST/DELETE /api/geoid`, where POST takes JSON `{filename, format, margin_deg, data_b64}`. Reports name the
grid (file, size, spacing, extent, sha256).

Validation (tests/test_geoidgrid.py; `reports/geoid_validation_vs_proj.txt`):
- Against PROJ 9.8.1 `vgridshift` (bilinear) on `us_nga_egm96_15.tif` (cdn.proj.org) and PROJ's own test grid
  `egm96_15_downsampled.gtx`, 2000 global + 500 Beijing points each: max |ours − PROJ| 8.2e-13 m. Committed
  offline: the downsampled GTX, a 15×16 Beijing crop of the official grid, and 3 × 200 PROJ reference values
  (`scripts/geoid_proj_reference.py`).
- Round trips GTX / ESRI ASCII exact, ISG ≤ 5e-5 m (4 decimals); bilinear fields reproduced to 1e-9 m; the
  GeoTIFF reader equals the existing `gnss.EGMGrid` reader on `data/sample/egm96_beijing.tif` to < 1e-9 m.
- ISG 2.0 specification examples: example 1 (dms, cell bounds) and example 2 (deg, node bounds) read as the
  same 4×6 grid with 4 nodata nodes. Example 3 (sparse) gives coordinates that put the first value at 40°N where
  examples 1/2 (north-to-south rows) put it at 41°N. Each file is read by its own coordinates.
- Synthetic network with a non-planar ζ (curvature 4 mm/km² + ripple, 1′ grid):
  - `grid` recovers H to 1.2e-9 m (dof 22); `grid_offset` recovers a 0.35 m offset to 2e-9 m (dof 21).
  - The `plane` model cannot represent this field. It flags levelling runs as blunders and H ends up 0.11 m off.
  - Design with `grid` equals design with per-point `given` ζ (σ ≤ 1e-6 mm, r_i ≤ 1e-9).

Limits: robust estimation is an IRLS with equivalent weights on the same Gauss-Newton model (no robust start of the
coordinates, no robust ζ); ζ partials w.r.t. E/N are neglected (geoid slopes ~1e-4; the iteration follows
the current position); grids must be geographic (lat/lon), and projected ISG grids are refused; the map and
header statistics still show the per-type design.


## Robust estimation (IGG-III / Huber)

`robust=igg3` or `robust=huber` (CLI `--robust`, API `robust=`, panel 「稳健」) adds an equivalent-weight iteratively
reweighted solution of the same system. The least-squares and Baarda results are unchanged; the robust solution is
`result["robust"]`. The same options exist for the separate levelling and 3-D GNSS adjustments and (older, MAD scale) the
planar one.

- **Standardized residual** `z_i = v_i / σ(v_i)` with the exact residual covariance of the equivalent-weight solution,
  `Q_v = (I − H̄) Q (I − H̄)ᵀ`, `H̄ = A (AᵀP̄A)⁻¹ AᵀP̄`. With `P̄ = P` this is `Q − A (AᵀPA)⁻¹Aᵀ`, so the redundancy
  components r_i are inside (for uncorrelated observations z = Baarda's w). The textbook `Q − A (AᵀP̄A)⁻¹Aᵀ` is not used
  for down-weighted observations because it can go negative. A GNSS baseline (3 rows) gets one factor from its largest
  component; `fixed_h` pseudo-observations are not reweighted. Scale: `prior` σ0 = 1 (default, same as Baarda) or `mad`
  1.4826·median|z|.
- **IGG-III** (周江文 1989 IGG scheme; 杨元喜 1994 equivalent-weight form): factor 1 for |z| ≤ k0; `(k0/|z|)·((k1−|z|)/(k1−k0))²`
  for k0 < |z| ≤ k1; 0 for |z| > k1 (kept as 1e-10 so the normal matrix stays regular). Defaults k0 = 1.5, k1 = 3.0. The
  literature gives k0 = 1.0–1.5 and k1 = 2.5–8.0 (teaching texts 2.5–3.0; 杨元喜 et al. 2013: k1 3.0–8.5). Any other pair,
  for example 2.0 / 4.5, is accepted as a **user value** (`--robust-k0/--robust-k1`, API `robust_k0/robust_k1`, panel
  fields); it is recorded in the result and not presented as a standard.
- **Huber**: factor 1 for |z| ≤ c, `c/|z|` beyond; c = 1.345 (Huber 1981, 95 % efficiency), user-settable.
- **Iteration**: IGG-III is redescending, so started from least squares one blunder smears into its neighbours and good
  observations are rejected at once (the iteration can lose rank). A Huber phase (convex, unique) therefore runs first
  (rows tagged `phase = huber` in the iteration table). Convergence: max change of the factors ≤ 1e-6. If a rejected set
  would leave the normal matrix rank-deficient, only the largest residual is rejected and the others are held
  (`rank_protected`). If IGG-III keeps flipping between two sets (the blunder is spread over observations that alone fix
  a parameter) the Huber solution is returned and `fallback = "huber"` is reported.
- **Output** (`result["robust"]`): method, k0/k1/c, scale mode, converged, `iterations` (per iteration: phase, scale,
  max|z|, max factor change, counts, factors < 1 by observation id), `observations` (id, kind, final factor, status
  ok / downweighted / rejected, |z| initial and final, r_i), `rejected`, `downweighted`, coordinates, and `comparison`
  with the Baarda removal (agree, only-Baarda, only-robust) and coordinate differences robust − LS, robust − Baarda,
  Baarda − LS (mm). The Markdown report and the panel show the iteration table, the weights and the comparison.

Checks (`tests/test_robust_irls.py`, synthetic UTM 50N project, seed 7, ζ plane): +30 mm on levelling run L34 — IGG-III
rejects exactly L34 (same as Baarda), the solution differs from the Baarda solution by < 0.5 mm and from the blunder-free
least-squares solution by 0.36 mm (least squares with the blunder: 6.1 mm); Huber down-weights L34 (factor < 0.6) and is
2.8 mm from the blunder-free solution. +60 mm on G45-Z and +15″ on angle A643 are also located (blunder-free solution
2.2 mm / 0.4 mm away, least squares 16.8 mm / 2.0 mm). A +50 mm distance error D46 on P6 (three distances fix its
position) cannot be separated: IGG-III falls back to Huber and says so.
