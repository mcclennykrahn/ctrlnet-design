# product_gridshift — NTv2 / GeoTIFF horizontal grid shifts + EPSG area-of-use polygons

## What

### (1) Horizontal grid shifts (`src/ctrlnet/gridshift.py`, `gridshift_cli.py`)

* Readers:
  * NTv2 `.gsb` in both byte orders, with nested sub-grids, validated like PROJ's `NTv2GridSet::open`.
  * PROJ GeoTIFF `HORIZONTAL_OFFSET` grids (GTG) through rasterio. This covers band descriptions, `positive_value`,
    UNITTYPE (arc-second / degree / radian), settings carried between IFDs, `grid_name` / `parent_grid_name` hierarchy or
    extent containment, Point vs Area origin, and numerically ordered `GTIFF_DIR:n`.
* Arithmetic replicates PROJ `hgridshift` (`grids.cpp`): float32 node shifts in radians, first-match grid then child
  selection with PROJ's epsilon, bilinear interpolation with edge snapping, iterative inverse (10 iterations, 1e-12),
  |lat| ≤ 90° check, and adjlon on input and on forward output.
* Project integration:
  * `import` crops the grid to the project points plus a margin and stores it in `metadata.horizontal_grid` (float32 +
    zlib + base64, with file name and SHA-256; at most 2×10⁶ nodes). `show` and `clear` are also provided.
  * `project` / `transform_project_grid` handles both directions and an optional target CRS:
    * points go TM → lat/lon → grid → target TM, with heights unchanged;
    * GNSS baselines become T(x+v) − T(x), with covariance propagated through a numerical Jacobian;
    * the NTv2 header ellipsoids are checked against the project and target CRS, with a warning on mismatch;
    * the record has kind `grid_shift`. Report section 1.1 shows the grid name, format, file and SHA-256, the sub-grids
      used and the from → to systems.
* Interfaces:
  * CLI: `ctrlnet gridshift info|apply|import|show|clear|project`.
  * API: `GET/POST/DELETE /api/gridshift` and `POST /api/gridshift/preview`.
  * Panel "水平格网改正": upload, clear, inverse, target CRS, and a preview table showing sub-grid, Δφ/Δλ, ground shift
    and ΔE/ΔN.
* `tmcrs` adds ETRS89 UTM 28N–38N (25828–25838), DHDN 3° GK 2–5 (31466–31469), NAD27 UTM 3N–22N (26703–26722) and
  NAD83 UTM 3N–23N (26903–26923).
* `tests/data/gridshift/`: 21 unmodified upstream grids, about 800 KB in total. Their git blob ids equal the upstream
  PROJ / PROJ-data blobs. Sources and licences are in that folder's README.md.

### (2) EPSG area-of-use polygons (`src/ctrlnet/epsg_extents.py`, `epsg_extent_polygons.json`)

* proj.db's extent table has bounding boxes only, so polygons come from the EPSG registry API
  (`apps.epsg.org/api/v1/Extent/<code>/polygon`), fetched by `scripts/helmert_library_build.py --polygon-cache`.
* Coverage and checks: 16 extents. Names and bounding boxes were checked against proj.db v12.029 and all 16 match.
  Revision dates are recorded.
* Storage: quantised to 1e-5°, with int32 deltas, zlib and base64. The file is 993,653 bytes with 239,726 vertices and
  is included in the wheel; this was checked by building the wheel and importing from a clean venv.
* Point test: the even-odd rule, covering holes and multi-part polygons. It also tries lon±360, because extent 2423
  reaches 190.43°.
* Use: `LibraryEntry.area_check` and `contains`, the library search, and the outside-area warning in `datum_transform`
  (text "按EPSG 区域多边形 <code>判断"; the record gets `area_of_use_check`). The panel's library info names the polygon.

## Validation (real numbers)

* **Grid shift vs PROJ 9.8.1 hgridshift** (pyproj 3.8.0, validation-only venv):
  * Committed reference: 21 grids, 1313 points, forward and inverse, 2626 evaluations. Points cover the interior,
    corners, nodes, edges, 1e-6 and 1e-3 of a cell in and out, and outside.
    * 2304 evaluations have a result on both sides. Max difference: forward 3.16×10⁻⁹ m, inverse 3.16×10⁻⁹ m.
    * 320 are rejected by both.
    * 2 differ, both deliberate: PROJ's inverse accepts lat 90.000001° on `test_hgrid_tiled*.tif`; ctrlnet rejects
      |lat| > 90° (PROJ's forward also rejects it). This is documented and listed as KNOWN in the test.
  * Full Canadian NTv2 as GeoTIFF (`ca_nrc_ntv2_0.tif`: 114 sub-grids, 4 top-level, depth 1; not committed): 3780
    points × 2.
    * 7538 evaluations have a result on both sides: forward max 1.58×10⁻⁹ m, inverse max 2.71×10⁻⁹ m.
    * 22 are rejected by both; 0 differ.
* **New TM CRSs vs PROJ** (11 CRSs): max 2.79×10⁻⁹ m.
* **CLI:** BETA2007 at (50.5°, 8.5°) gives Δφ −4.340″ and Δλ −3.522″ (sub-grid DHDN90).
* **Polygons vs shapely 2.2.0** on the *unquantised* API polygons: 4000 points per extent, 64,000 in total,
  0 mismatches.
* **How much the bounding boxes overstated**: share of points inside the bbox but outside the polygon, 2000 per extent.
  ED50 west Europe 68.5 %, FSU 54.5 %, UK 61.3 %, Australia GDA 60.5 %, Ordos 1.3 %, World 0 %.
  Beijing (39.9°N, 116.4°E) is inside the FSU bbox but outside the polygon; Anadyr is inside both.
* **e2e** (browser, DHDN EPSG:31467 project):
  * Uploading BETA2007.gsb stores a 42-node crop. Status: "工程点 3/3 在格网内；所用子格网：DHDN90 3 点".
  * Preview → EPSG:25832: 3 rows, 1 GNSS baseline, maximum ground shift 148.394 m. Point A: Δφ −4.1789″,
    Δλ −3.5604″, shift 147.218 m.
  * Point A's E/N equal the in-process library result to 1e-6 m.
  * The inverse without a target CRS gives the header-ellipsoid warning.
  * The Helmert library info shows "按 EPSG 区域多边形 3466 判断".
* **pytest:** see pytest.txt. `test_gridshift.py` has 44 tests and `test_helmert_library.py` 32.
* **Fuzz** (ad hoc, not committed): 600 truncated or corrupted copies of 3 NTv2 and 2 GeoTIFF grids, read and applied
  forward and inverse. 0 non-`GridShiftError` exceptions after the fix (before it: 136 escaped from the GeoTIFF reader).

## Self-review / re-review (direct executor; no independent AI reviewer)

* Found and fixed during review:
  * The preview's "max horizontal shift" was the E/N difference. Across CRSs it showed 3,000,069.715 m, because it
    included the zone and false-easting change. It is now the ground length of the grid shift (source ellipsoid M/N
    radii), with a per-row `shift_m` and a new table column. A test checks that it is CRS-independent and equals the
    E/N shift within 0.1 m in the same CRS.
  * `dlon_arcsec` was not wrapped. A shift across ±180° reported about −1,296,000″. It is now wrapped, with a synthetic
    antimeridian grid test.
  * Damaged GeoTIFFs raised raw `RasterioIOError` / `UnicodeDecodeError`, which would be an HTTP 500. They now raise
    `GridShiftError` (422). GeoTIFF resolution and size are validated like NTv2 (zero resolution would have meant a
    division by zero at apply time).
  * A NaN or negative `margin_deg` was accepted (`max(nan, 0)` is nan) and is now rejected.
  * Earlier, during implementation: longitude wrap and the latitude check (test_hgrid_tiled), the two-level test TIFF's
    real structure (IFD0 → IFD2, IFD1 second top-level, same as PROJ), and an import-outside test that used the wrong
    grid. ntf_r93's bbox covers Frankfurt; this is documented as a limit.
  * Docs: an API `area_check` claim was corrected to match the code.
* Re-review covered:
  * crop preserves selection for points inside the crop box;
  * the inverse's grid switching;
  * header-ellipsoid side swapping on inverse;
  * the output drops `horizontal_grid`;
  * report rendering asserted through `/api/report.md`;
  * Python 3.9 syntax (`from __future__ import annotations`);
  * no pyproj or shapely runtime dependency;
  * wheel contents;
  * upstream blob ids of all committed grids.
* Not changed: `datum_transform`'s own `max_horizontal_shift_m` is still the E/N difference, so a Helmert preview with
  a `target_crs` in another zone would show the same kind of inflated number. That code was already pushed earlier;
  it is noted here for a follow-up.
* Limits:
  * Validity is checked only against the grid extent, not the EPSG area.
  * Horizontal offset grids only: no NADCON (.las/.los), NADCON5, OSTN15-style 3-D, velocity or vertical grids.
  * NTv2 accuracy values are ignored; only GS_TYPE=SECONDS is supported.
  * Polygons are quantised to about 1.1 m and come from the current EPSG API, not a v12.029 snapshot (bboxes checked
    equal).
