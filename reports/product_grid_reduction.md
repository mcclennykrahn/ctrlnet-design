# product_grid_reduction — raw terrestrial observations reduced to the TM grid

## What
- New `ctrlnet.reduction`:
  - Distance chain:
    1. Slope → Δh, from the zenith (with refraction k) or from the mark heights + hi/ht.
    2. → arc on the ellipsoid, or on the geoid ("sea level"), using the sphere R_α.
    3. × line scale factor K = grid chord / geodesic.
  - Directions + δ (t−T); angles + δ(front) − δ(rear).
  - Geodetic azimuths (opt-in) → α − γ + δ.
  - K and δ are computed exactly from the geodesic between the points (geographiclib on the TM inverse of the
    project E/N); no series.
  - Heights: `h_ell`, else H + `zeta_m` / constant N.
  - Audit record `metadata.reduction` on every reduced observation; nothing is ever reduced twice.
- CRS: UTM WGS 84, CGCS2000 3° (EPSG:4513–4554), and newly GDA94/GDA2020 MGA (EPSG:28348–28358 / 7846–7859,
  GRS80) in `tmcrs`.
- Import is optional:
  - CSV columns `zenith`/`zenith_unit`/`hi`/`ht`/`distance_type`.
  - GSI keeps slope (31) + zenith (22) + hi (88) / ht (87) when reduction is requested.
  - The import summary warns when zenith/slope data were imported without reduction.
  - Merge carries the raw keys and drops a stale reduction record.
- CLI:
  - `ctrlnet import|new … --reduce [--surface ellipsoid|sealevel] [--refraction-k] [--geoid-n] [--azimuth]
    [--no-grid] [--no-arc-to-chord]`.
  - New `ctrlnet reduce project [--dry-run] [--rows]`.
- API:
  - `reduce` object on `POST /api/observations/import`.
  - New `POST /api/observations/reduce` (dry_run).
  - Invalid options → 422.
- Panel: the import block's "归算至投影面" checkbox with surface / k / constant N. The status line shows the counts,
  K range, largest distance change and largest t−T.
- Report: section "2.3 观测归算至投影面", one row per reduced observation (Markdown/HTML/PDF).
- Docs: `docs/grid_reduction.md` (new) and `docs/field_io.md`.

## Validation (real numbers)
- Textbook: GDA Technical Manual worked example Flinders Peak → Buninyong, MGA55. Values as reproduced in
  Geoscience Australia's GeodePy tests; the manual PDF itself could not be downloaded from this box.

  | Quantity | ctrlnet | Published / derived |
  |---|---|---|
  | Coordinates | Δ ≤ 0.05 mm | published E/N |
  | Ellipsoidal distance | 54 972.2711 m | 54 972.271 m |
  | Line scale factor K | 1.000363967 | 1.00036397 |
  | Grid distance | 54 992.2792 m | 54 992.279 m |
  | Azimuth − γ vs tangent grid bearings 305°17′01.7259″ / 125°17′41.8518″ | within 0.0031″ / 0.0003″ | published azimuths rounded to 0.01″ |
  | δ12 / δ21 | +19.459″ / −20.667″ | +19.459″ / −20.667″ (published chord bearing − published tangent bearing) |
  | Point psf | 0.99999287 | 0.99999287 |
  | Point convergence | +1.2439811331° | −1.2439811331° (GDA sign convention is opposite) |
  | Full chain from the exact h = 0 EDM chord | within 1 mm of 54 992.279 m | — |
- PROJ 9.8.1 (pyproj 3.8.0 scratch venv; `scripts/reduction_proj_reference.py` →
  `tests/data/reduction/proj_reference.json`): 48 lines, 0.3–25 km, h 0–3000 m, in EPSG:32650 / 4547 / 4527 / 7855.

  | Quantity | Worst error vs PROJ |
  |---|---|
  | Ellipsoid distance | 0.00001 mm |
  | K | 0.011 ppb |
  | δ | 0.00099″ |
  | Point k | 0.038 ppb |
  | γ | < 0.00001″ |
  | Slope→arc via heights | 0.0034 mm |
  | Slope→arc via zenith (k = 0) | 0.00045 mm |
  | Target height from zenith | 0.24 mm |

  End to end, the reduced grid distance equals the PROJ chord (tolerance 0.03 mm) and the reduced geodetic azimuth
  equals the PROJ chord bearing (tolerance 0.003″) on all 48 lines.
- Cross-check against the existing Simpson `edge_reduction`: K within 2e-9 and δ within 0.01″.
- Network: CGCS2000 3° EPSG:4547, 4 points 130–150 km east of the CM at 300–900 m. Raw slopes are exact, zeniths
  apparent with k = 0.13, and directions given.
  - Line scale 1.00022922–1.00026330; largest distance change 12 188.5 mm (slope → grid, Δh up to 568 m); largest
    t−T 4.39″.
  - Adjusted free points are within 0.047 mm (K3) and 0.033 mm (K4) of the true grid. The 0.1 mm rounding in the
    point file sets this floor.
  - The same observations unreduced: K3 off by 17.48 m.
- pytest: `tests/test_reduction.py` has 64 tests; full suite 1502 passed, 3 skipped, 2 xfailed. Browser e2e: the new fifth
  project "reduction" runs the panel import with "归算至投影面" ticked (merge of 22 raw values into the design
  network). Measured panel dof 14, σ̂0 0.00097, errors vs the true grid 0.046 / 0.017 / 0.047 / 0.033 mm. The
  report Markdown contains §2.3. Exit 0.

## Review
- Self-review:
  - An invalid option value (e.g. `refraction_k: "x"`) gave 409 instead of 422. Fixed; test added.
  - Panel race: `ctrlnetReady` can fire before `setupMeasured` binds the checkbox. The options panel's visibility
    is now synced at bind time; the e2e waits for `ctrlnetImportBound`.
- Re-review:
  - The merge path previously copied only value/prior keys. It now carries the raw keys, and the reduction record
    always matches the stored value (a stale record is dropped when a raw value is re-imported).
  - The zenith route needs only the station height, so a missing target height is no longer an error there.

## Limits
- Neglected: deflection of the vertical, skew-normal and normal-section/geodesic terms. Priors are unchanged.
  Azimuths are reduced only on request (default: treated as grid).
- Lambert/other projections are not supported (refused with a message).
- Pre-existing, not changed here: a project with zero observations can't load the dashboard (`/api/project` 500,
  rank deficiency). The e2e therefore imports field values into a design network.
