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

Hybrid `obs-csv` columns: `id, kind, label, residual, unit, statistic, redundancy, mdb, mdb_unit, status, value, value_unit, sigma, sigma_unit`.
`unit` is the unit of `residual` and `mdb` (mm for lengths, heights and GNSS X/Y/Z components, arcsec for
angles); GNSS baselines give three rows `id.X/.Y/.Z` (per-component residual, w, r_i, MDB). The last four columns
(appended, so the first ten keep their positions) are the observed value and its a-priori sigma in the same units
as the separate-model `obs-csv`: `value` in m (distances, height differences, GNSS dX/dY/dZ) or deg
(azimuth / direction / angle) with `value_unit` `m` | `deg`; `sigma` in mm or arcsec with `sigma_unit` `mm` | `arcsec`
(distance: the model's a + b·ppm sigma; angles: `sigma_arcsec`; levelling: the stored or per-km / per-station sigma;
GNSS: square root of the covariance diagonal, per component). Note that the separate-model `unit` column is the unit of
`value`, whereas here `unit` stays the unit of `residual`; use `value_unit` / `sigma_unit` for the new columns.
A hybrid result cached before these columns existed is completed from the stored observation rows. GeoJSON line
properties of a hybrid export carry the same four fields.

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
the ζ parameters; per observation σ, redundancy r_i, MDB = sqrt(λ0) / sqrt((P Qv P)_ii) with λ0 = 7.849
(α 0.05, power 0.80, δ0 = √λ0 ≈ 2.8016; per X/Y/Z component for baselines), and the external reliability
(largest point displacement caused by an undetected MDB, in mm, and the affected point); summary maxima,
min r_i, max external, trace(R) = dof. This design-stage λ0 is unchanged and is not the measured-path
Baarda pair (α0 = 0.001, power = 0.80, rounded δ0 = 4.13, λ0 = 17.075); see
[Reliability](measured_adjustment.md#reliability-r_i-mdb-external).

Verification (tests/test_hybrid_design.py):

- Synthetic network without any values: dof 19, trace(R) 19, equals the a-priori σ of the measured adjustment
  on exact observations (≤ 1.7e-7 mm), r_i ≤ 3e-8, ζ σ rel. 1e-6. Max mp 7.43 mm, max σH 2.65 mm, min r_i
  0.202; max MDB distance 31.8 mm, angle 5.7″, levelling 15.9 mm (L46 = L65, in series), GNSS 24.9 mm.
- Levelling and planar+levelling projects equal the per-type designs: σH ≤ 2e-7 mm, r_i ≤ 1e-12, MDB rel. 1e-9,
  planar σE/σN ≤ 1e-9 mm (an azimuth with r = 0 has no MDB in both).
- Ghilani §17.8 on UTM 16N equals the ECEF baseline design: dof 27, r_xyz ≤ 1e-12, MDB rel. 1e-9, min r 0.446,
  σh vs σU ≤ 0.0002 mm.


The measured combined adjustment (`--measured --model hybrid`) uses the same r_i / MDB / external
formulae, by default with the Baarda (1968) pair α0 = 0.001, power = 0.80. These two values can be
set on the measured path (`--reliability-alpha` / `--reliability-power`, API and the panel fields
「可靠性 α0」 / 「功效」); the design-stage λ0 = 7.849 is not changed by them. The report section
「可靠性（r_i / MDB / 外部）」 and the measured panel show the α0, power, δ0 and λ0 actually used,
min r_i, the largest MDB and the largest external displacement. Cache key: `reliability_v=1`, plus
non-default α0 / power only.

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


## Levelling datums (fixed, weighted, free, quasi-stable)

The combined adjustment accepts the same height-datum options as stand-alone levelling (`leveling_datum` /
`--leveling-datum`, `quasi_stable` / `--quasi-stable`, panel 「水准基准」), with the same error messages.

* **auto** (default): weighted if any point has `sigma_H` / `sigma_h_mm` / `sigma_h_m`, otherwise fixed if any
  `fixed_h` or `fixed_3d` is set. It never silently becomes a free net.
* **fixed**: hard `fixed_h` / `fixed_3d` pseudo-observations (σ = 1 µm).
* **weighted**: the height pseudo-observation uses that point's `sigma_H`. May be combined with hard-fixed heights.
* **free**: no height pseudo-observations; inner constraint ΣδH = 0 on the bordered normals `[N G; Gᵀ 0]`.
  Cannot be mixed with hard-fixed heights or with `sigma_H`. Planar `fixed` (E/N only) is allowed.
* **quasi** / **quasi:A,B**: the same inner constraint on a named subset. `fixed_3d` counts as a hard height fix.

The constraint is on orthometric (or normal) height corrections δH = δh − (∂ζ/∂params)·δparams, not on raw δh,
so it stays correct with a constant, plane or grid-offset ζ model (E/N partials of ζ are already neglected in
the functional model). Degrees of freedom are n − rank. Design uses the same datum and reports it in `summary`.

Validation (`tests/test_hybrid_leveling_datums.py`): a levelling-only hybrid run of Ghilani & Wolf Example 12.1
(dummy E/N, `zeta=none`) reproduces the book and the stand-alone engine to 1e-10 m for fixed and quasi-stable A
(A stays 437.596 m); free-net relative heights match the fixed-A solution and Σ(H−H0) = 0; a three-point weighted
net matches independently assembled normal equations. A free datum on the synthetic hybrid project (which has
`fixed_3d` / `fixed_h`) is rejected with the same wording as the stand-alone engine.

## Robust estimation (IGG-III / Huber)

`robust=igg3` or `robust=huber` (CLI `--robust`, API `robust=`, panel 「稳健」) adds an equivalent-weight iteratively
reweighted solution of the same system. The least-squares and Baarda results are unchanged; the robust solution is
`result["robust"]`. The same options exist for the separate levelling and 3-D GNSS adjustments and for the planar network (product default; the older planar engine is kept as `robust_engine=legacy`).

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


## Variance component estimation (Helmert / Förstner)

`vce=helmert` or `vce=forstner` (CLI `--vce`, API `vce=`, panel 「方差分量」) estimates one **variance factor** per
observation type: distances, angles (angle / direction / azimuth together), levelling height differences, GNSS
baselines. The covariance is `C = V0 + Σ f_g Q_g`: `Q_g` is the nominal (a priori) covariance of group g as it comes from
the observation sigmas, `f_g` its factor (`f = 1`: the a priori precision is right; σ factor = √f), `V0` the part that is
not estimated (reference group, groups with too little redundancy, the `fixed_h` datum pseudo-observations). The module is
`ctrlnet.varcomp`; the older `ctrlnet.vce.estimate` (independent groups of a fixed linear model) is unchanged.

**Formulas.** With `P = C⁻¹`, `N = AᵀPA`, `W = P − PAN⁻¹AᵀP`, `V_g = f_g Q_g`:

- *Helmert, rigorous* (Helmert 1907; Grafarend & Schaffrin 1979; Teunissen & Amiri-Simkooei 2008, the form used here):
  `h_gh = tr(W V_g W V_h)`, `q_g = vᵀP V_g P v − tr(W V_g W V_0)`, solve `H s = q`, update `f_g ← f_g·s_g`, repeat until
  every `s_g = 1` (tolerance `1e-4`). `D{s} = 2 H⁻¹` gives the standard deviation of each factor. For block-diagonal `C` this
  is exactly the textbook system `h_kk = n_k − 2tr(N⁻¹N_k) + tr((N⁻¹N_k)²)`, `h_kj = tr(N⁻¹N_jN⁻¹N_k)`, `c_k = v_kᵀP_kv_k`
  (Şahin et al. 1992; Yavuz 2011, Int. J. Phys. Sci. 6(6)); the test evaluates that literal form independently.
- *Förstner, iterative*: `s_g = vᵀP V_g P v / tr(W V_g) = v_gᵀP_gv_g / r_g` with the **group redundancy**
  `r_g = n_g − tr(N⁻¹N_g)` (`Σ r_g = n − u`). Its fixed point is the REML solution (iterated MINQUE = REML); the test
  maximises the REML likelihood numerically and gets the same factors (relative difference < 1e-4). I did not find the
  Chinese textbook name 「简化公式」 for this form confirmed, so it is only called Förstner / iterative ratio form.
- The rigorous estimator is unbiased for the factors at one step (simulation, 1500 draws, within 4 standard errors); the
  Förstner ratio form is not exactly unbiased but is preferred when redundancy is small because it cannot go negative.

**Handling (software rules, all adjustable, not standard coefficients).**

- A group whose redundancy (at the current weights) is below `min_redundancy` (default **2**) is not estimated: its factor goes
  back to the start value 1 and it is flagged `low_redundancy`; a group whose own estimate makes its redundancy collapse
  (the factor runs to 0 and the group acts as exact) is treated the same way.
- A non-positive Helmert estimate: the factor is set to the floor (`floor = 0.01`), frozen, flagged `negative`; the
  other groups continue. A factor above `cap = 1e4` is clamped and flagged. Use `forstner` if negative estimates keep occurring.
- `reference` (e.g. GNSS): that group stays at 1 and the others are relative to it (`ratio_to_reference`). Without a
  reference all factors are estimated and `vᵀPv` equals the degrees of freedom by construction, so the **overall χ² test is
  trivially passed** and σ̂0 = 1; the group tests carry the information.

**Tests per group** (`groups[*]`): (1) the *a priori* model, `T0_g = vᵀP V_g P v` at factor 1 against the two-sided
`χ²(r_g)` interval (`group_test_initial`; approximate, with fractional degrees of freedom `r_g`); (2) the interval of the
estimated factor, `[f r/χ²₁₋α/₂(r), f r/χ²α/₂(r)]` (`factor_interval`), and `prior_consistent` = whether 1 lies inside.
With the final weights `T_g = r_g` trivially, so that is not shown as a test.

**Order with outlier handling** (`result["vce"]["order"]`, also in the report):

1. Baarda data snooping with the a priori stochastic model gives the first removed set.
2. VCE on the kept observations, **without** robust weights (a blunder would inflate the factor of its group).
3. Baarda again with the covariance scaled by the factors; if the removed set changes, back to step 2 (at most 4 rounds,
   `rounds[*]` list the sets; `stable = false` if it still moves).
4. Robust estimation (IGG-III / Huber) last, on the scaled covariance; robust weights never feed back into the factors.

Why: a wrong a priori sigma makes Baarda reject good observations, and blunders make the variance factors too large, so
neither can be done once and for all. Known effect, measured below: when the a priori model is badly wrong, the first Baarda
removals still bias the factor of the removed group a little downwards (levelling −10 %); `max_remove 0` (no removals)
removes that bias but then blunders enter the factors.

**Output** (`result["vce"]`): method, reference, converged, iterations, tolerance, `groups` (label, rows, status,
factor, σ factor, standard deviation from `2H⁻¹`, redundancy before / after, interval, group test), `history` (factors,
`ŝ`, redundancies, frozen groups per iteration), `rounds`, `prior` (σ̂0, χ², removed set of the a priori run), `notes`,
`order`. Coordinates, σ̂0 and error ellipses of the final result use the scaled covariance. Only for `model = hybrid`;
the separate-model adjustment returns an error (HTTP 422, report 400) because the networks do not share a stochastic model.
Cache keys of runs without VCE do not change.

**Validation** (`tests/test_varcomp.py`; `scripts/run_vce_montecarlo.py`): synthetic 4×4 network, 42 distances, 32 angles,
23 levelling, 72 GNSS rows, nominal sigmas fixed, noise drawn with true factors distance 4, angle 0.25, levelling 2.25,
GNSS 1 (so the a priori precision is wrong for three groups). 100 seeds each:

| run | distance (4) | angle (0.25) | levelling (2.25) | GNSS (1) |
|---|---|---|---|---|
| Helmert, Baarda rounds on | 3.97 ± 0.11 | 0.240 ± 0.010 | 2.02 ± 0.09 | 0.992 ± 0.023 |
| Förstner, Baarda rounds on | 3.95 ± 0.11 | 0.246 ± 0.009 | 2.02 ± 0.09 | 0.983 ± 0.022 |
| Helmert, no removals | 4.10 ± 0.11 | 0.240 ± 0.010 | 2.25 ± 0.09 | 1.006 ± 0.022 |
| Helmert, reference GNSS | 3.98 ± 0.11 | 0.236 ± 0.010 | 2.06 ± 0.09 | 1 (fixed) |

(mean ± standard error of the mean; 95 % intervals cover the true factor in 85–95 % of runs, a little below nominal
because the interval uses `χ²(r)` and ignores the estimation noise of the weights). With a correct a priori model the
factors average 1.0 and the group tests pass in ≥ 85 % of 40 cases.

**Textbook example not reproduced.** 崔希璋《广义测量平差》(chapter 3: 赫尔墨特方差分量估计、二次无偏估计) numeric
examples were not available here, and the raw data of the published Istanbul triangulation example (Yavuz 2011:
448 directions + 208 distances, 7 iterations, weights 0.2575835929 / 0.1689553333) is not public, so neither is
reproduced; the tests use the literal published equations on random systems, a hand-solvable two-group case, a REML
check and simulation instead. If you have a book example, its data go into `tests/test_varcomp.py` as a new case.

Limits: groups are by observation type only (no per-instrument or per-session groups); groups are uncorrelated with each
other; GNSS rows share one factor for all three components; datum pseudo-observations and the ζ model are not estimated;
the least-squares estimate of a group with few rows is very noisy (levelling with 23 rows: sd 40 %).

