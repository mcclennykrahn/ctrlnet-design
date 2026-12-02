# Reduction of raw terrestrial observations to the grid (`ctrlnet.reduction`)

Field distances and directions are measured on the terrain; a planar adjustment in a Transverse Mercator
CRS needs **grid** quantities.  `ctrlnet.reduction` performs the classical chain, optionally on import:

```
slope S ──(zenith Z + refraction k, or mark heights)──▶ Δh
        ──(sphere R_α, axis heights h₁ h₂)──────────────▶ arc s on the ellipsoid (or geoid)
        ──(line scale factor K = grid chord / geodesic)─▶ grid distance L = K·s
direction r ──▶ r + δ(station→target)          δ = T − t (arc-to-chord, "t−T")
angle  w   ──▶ w + δ(station→front) − δ(station→rear)
geodetic azimuth α (opt-in) ──▶ α − γ + δ      γ = meridian convergence (true − grid north)
```

## CRS

Every CRS of `ctrlnet.tmcrs.tm_params`: WGS 84 UTM, CGCS2000 / Xian 1980 / Beijing 1954 3° and 6°
Gauss–Krüger, GDA94 / GDA2020 MGA, ED50 / ETRS89 / DHDN / NAD27 / NAD83 UTM (or GK) zones, and a
custom local TM (`TM:ell=…,cm=…,fe=…,fn=…,k0=…`, optional `h0` / `lat0` for a projection surface).
Other CRS (LOCAL, Lambert, …) are refused with a clear message.

## Formulas

* **Zenith route** (row has `zenith`): geometric zenith `Z_g = Z + k·S/(2R)`; target axis height from
  the exact spherical triangle `(R+h_t)² = (R+h_i)² + S² + 2(R+h_i)·S·cos Z_g`, `h_i = h(station) + hi`.
  Only the station height is needed.
* **Heights route** (`distance_type=slope`, no zenith): `Δh = (h₂+ht) − (h₁+hi)`.
* **Horizontal** (default when neither is given): the distance is taken at the mean axis height.
* Ellipsoid chord `s₀ = √((S²−Δh²)/((1+h₁/R)(1+h₂/R)))`, arc `s = 2R·asin(s₀/2R)`, `R = R_α =
  MN/(M sin²α + N cos²α)` at mid-line.
* **Reference surface**: `ellipsoid` (default) uses ellipsoidal heights `h` — point `h_ell`, else
  `H + ζ` with the point's `zeta_m` (height anomaly, e.g. from the project geoid grid) or a constant
  `geoid_n_m`; `sealevel` uses `H` directly (classical sea-level distance; neglecting N changes the
  scale by N/R ≈ 0.157 ppm per metre, cf. NOAA Manual NOS NGS 5 §4.1).
* **K and δ** are computed from the geodesic between the points' geographic positions (TM inverse of the
  project E/N, `geographiclib`): `K = chord(E,N)/s_geodesic`, `δ = T − (α − γ)`.  This is exact (no series
  truncation); approximate project coordinates are sufficient (δ and K vary slowly).
* Neglected: deflection of the vertical, skew-normal and normal-section/geodesic terms; priors σ are
  unchanged.  Each reduced observation stores an audit record in `metadata.reduction` (raw value,
  input route, heights, Δh, R, arc, K or δ, CRS, options) and is never reduced twice; re-importing a
  raw value over it drops the stale record.

## Use

* CLI import: `ctrlnet import obs.csv --project p.sqlite --reduce [--surface ellipsoid|sealevel]
  [--refraction-k 0.13] [--geoid-n N] [--azimuth skip|geodetic] [--no-grid] [--no-arc-to-chord]`;
  `ctrlnet new … --crs EPSG:4547 --reduce` likewise.
* CLI project operation: `ctrlnet reduce p.sqlite [--scenario S] [--dry-run] [--rows]` reduces the
  scenario's not-yet-reduced observations (new scenario version) or previews them.
* Panel: “导入外业观测” → tick **归算至投影面**, choose the surface, k and an optional constant N; the status
  line reports the counts, K range, the largest distance change and the largest t−T.
* API: `POST /api/observations/import` with `"reduce": {"surface": "ellipsoid", "refraction_k": 0.13,
  "geoid_n_m": null}`; `POST /api/observations/reduce` with `{"scenario", "options", "dry_run"}`.
* Report: section **2.3 观测归算至投影面** lists every reduced observation (raw → reduced value, change,
  route, Δh, R, arc, K / correction, CRS and surface).

## Validation (tests/test_reduction.py)

* **Textbook** — GDA Technical Manual worked example Flinders Peak → Buninyong (MGA zone 55, GRS80);
  values as reproduced in Geoscience Australia's GeodePy test suite (`tests/test_geodesy.py`,
  `tests/test_convert.py`; the manual PDF itself was not reachable from the build machine):
  coordinates within 0.05 mm, ellipsoidal distance 54 972.2711 m (published 54 972.271), line scale factor
  1.000363967 (published 1.00036397), grid distance 54 992.2792 m (published 54 992.279), tangent grid
  bearings from our azimuth and convergence match the published 305°17′01.7259″ / 125°17′41.8518″ to
  0.003″ (published azimuths rounded to 0.01″), arc-to-chord δ₁₂ = +19.459″, δ₂₁ = −20.667″ equal to the
  published chord bearing minus the published tangent bearing; point example psf 0.99999287 and
  |γ| = 1.2439811331° (sign convention opposite to GDA's).  The full chain from the exact h = 0 EDM chord
  reproduces 54 992.279 m within 1 mm.
* **PROJ 9.8.1** — `tests/data/reduction/proj_reference.json` from `scripts/reduction_proj_reference.py`
  (pyproj is not a ctrlnet dependency): 48 seeded lines 0.3–25 km, heights 0–3000 m, in UTM 50N,
  CGCS2000 3° CM 114 (EPSG:4547), CGCS2000 zone 39 (EPSG:4527) and MGA2020 zone 55 (EPSG:7855); slope
  distance and geometric zenith from PROJ ECEF, geodesic from `pyproj.Geod`, grid chord / bearings from the
  PROJ projection, δ from the projected tangent (point 1 m along the geodesic), scale and convergence from
  `get_factors`.  Worst agreement: ellipsoid distance 0.00001 mm, K 0.011 ppb, δ 0.00099″, point scale
  0.038 ppb, convergence < 0.00001″, slope→arc 0.0034 mm (heights) / 0.00045 mm (zenith); end to end the
  reduced grid distance equals the PROJ chord and the reduced geodetic azimuth equals the PROJ chord
  bearing (test tolerances 0.03 mm / 0.003″).
* **Network** — synthetic CGCS2000 3° network 130–150 km east of CM 114°E at 300–900 m (exact raw slopes,
  apparent zeniths with k = 0.13, directions): imported with reduction and adjusted, the free points come
  back within 0.05 mm of the true grid coordinates; the same observations without reduction are 17.5 m off.
