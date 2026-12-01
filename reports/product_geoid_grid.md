# product_geoid_grid — geoid / height-anomaly grid model for ζ in the hybrid adjustment

## What
- `ctrlnet.geoidgrid`: `GeoidGrid` (node-registered, bilinear, longitude wrap, no extrapolation, nodata-aware),
  readers GTX / ISG 2.0 / ESRI ASCII / GeoTIFF, writers GTX / ISG / ASC, `crop` (clipped to the grid),
  JSON record (float64, zlib, base64), project import / show / clear.
- Hybrid ζ models `grid` (no unknowns) and `grid_offset` (+ ζ0). ζ is taken at the TM inverse of the current
  E/N; the grid is named in results and reports (file, size, spacing, extent, sha256).
- Storage: `projects.metadata.geoid`. While it exists, the grid goes into the payload of levelling / GNSS
  scenarios, so the cache key changes. Projects without a grid keep their hash.
- Package export skips the embedded grid's provenance file names (they were false "missing dependencies").
- CLI `ctrlnet geoid import|show|clear`, `--zeta grid|grid_offset` (adjust, report). API `GET/POST/DELETE
  /api/geoid`, `zeta=grid*` on the design / measured / report endpoints. Panel: import block 高程异常格网 and two
  more ζ options.

## Real numbers
- Against PROJ 9.8.1 `vgridshift` (bilinear), 2000 global + 500 Beijing points (`reports/geoid_validation_vs_proj.txt`):
  - official `us_nga_egm96_15.tif` (721×1440, 0.25°): max |ours − PROJ| 8.24e-13 m;
  - PROJ's test grid `egm96_15_downsampled.gtx` (180×360): 5.93e-13 m.
  - Offline fixtures (3 × 200 PROJ values): < 1e-9 m in tests.
- GeoTIFF reader = existing `gnss.EGMGrid` on data/sample/egm96_beijing.tif: < 1e-9 m (200 points).
- Round trips: GTX / ASC exact; ISG ≤ 5e-5 m. Bilinear fields are reproduced to 1e-9 m. ESRI corner origin
  and nodata are handled.
- ISG 2.0 specification examples:
  - Ex. 1 (dms, cell bounds) and Ex. 2 (deg, node bounds) read as the same 4×6 grid with 4 nodata nodes;
    cell-centre value 48.04935 m.
  - Ex. 3 (sparse) is Ex. 1 mirrored in latitude. The spec itself is inconsistent here (Ex. 3 puts 30.1234 at
    40°N, while Ex. 1/2 have north-to-south rows that put it at 41°N); each file is read by its own coordinates.
- Synthetic UTM 50N network with a non-planar ζ (1′ grid, curvature 4 mm/km² + ripple):
  - Exact data: `grid` gives H to 1.2e-9 m (dof 22); `grid_offset` recovers a 0.35 m offset to 1.7e-9 m (dof 21).
  - Exact data, `plane` model: removes L34/L65 as "blunders" and H is 0.106 m off.
  - Noisy data (seed 7): `grid` σ0 0.804, max |dH| 5.1 mm; `grid_offset` ζ0 −0.3479 ± 0.0022 m;
    `plane` passes the global test after removing 2 levelling runs, but H is 95 mm off.
  - Design with `grid` = design with per-point `given` ζ (σ ≤ 1e-6 mm, r_i ≤ 1e-9).
- Browser e2e: GTX upload through the panel; status shows "工程点 6/6 可内插, ζ −8.070 … −7.924 m".
  The grid-model adjustment removes L34, dof 21, σ0 0.823; the ζ 格网 row is shown.
- pytest 1435 passed, 3 skipped, 2 xfailed (15 new tests in tests/test_geoidgrid.py).

## Review
- Self-review:
  - The browser e2e found that the default 0.1° margin exceeded a small grid and `crop` raised (lon outside).
    Crop now clips to the grid, and point coverage is checked separately. Unit test added; the import test now
    uses the default margin.
  - The e2e expected the grid name, but GTX has none; the name is the file stem.
  - The status text was clipped in the panel; it now wraps.
- Re-review:
  - Package export listed the provenance file name as a missing dependency (confirmed: `syn.gtx` was yielded);
    `geoid` is now excluded, with an export/import round-trip test.
  - Bare ValueError on non-numeric ISG/ASC tokens became GeoidGridError.
  - ISG sparse listings were unsupported and are now supported.

## Limits
- ζ partials w.r.t. E/N are neglected (the iteration follows the position).
- Geographic grids only (projected ISG is refused).
- The grid is embedded per snapshot payload, so crop it to the project area (cap 4e6 nodes).
- The validation script needs pyproj (not a dependency).
