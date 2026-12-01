# product_helmert_library — built-in EPSG transformation parameter library

## What

* `src/ctrlnet/helmert_library.json`: 17 transformations, extracted by `scripts/helmert_library_build.py` straight from
  PROJ 9.8.1 `proj.db` (pyproj 3.8.0; EPSG Dataset v12.029, 2025-10-02). They cover:
  * geocentric translations: ED50, NAD27, Tokyo, Beijing 1954;
  * PV / CF geog2D: ED50 ×2, OSGB36, DHDN, Amersfoort, CH1903, BD72, Pulkovo 1942, GDA94→GDA2020;
  * time-dependent geocentric: 6276, 7790, 8049;
  * Molodensky–Badekas: 1771.

  Units come from `unit_of_measure.conv_factor`: 9113 centesimal second, 9109 µrad, mm / mas / ppb, and rates per
  second × the EPSG:1029 year. Values are stored in m / ″ / ppm.
* Each entry records:
  * EPSG code, name, method and method code, accuracy, operation version;
  * source and target CRS (code, name, datum, ellipsoid a and 1/f);
  * epoch, rates and pivot;
  * area of use (name and bbox).

  The file-level provenance holds the dataset version, the tool, the extraction date (2026-12-01), the units and the EPSG terms URL.
* `ctrlnet.helmert_library` provides:
  * `transformations()`, `get_transformation(code | "EPSG:code")` and `search_transformations(q, lat, lon)`
    (the area check handles bboxes that cross the antimeridian);
  * `LibraryEntry.transform_geographic` and `provenance()`.
* `transform_project(..., epsg=)`:
  * Uses the library ellipsoids, swapped on reverse.
  * Warns when the project or target CRS ellipsoid differs from the transformation's.
  * Lists points outside the area of use (warning plus `points_outside_area_of_use`).
  * Records `library` (EPSG code, name, method, accuracy, area, provenance) in the record. Report section 1.1 shows the
    EPSG code and dataset.
* CLI:
  * `ctrlnet helmert library [--search q] [--at lat lon]`;
  * `forward|inverse --epsg N [--geographic]`;
  * `project --epsg N` (mutually exclusive with `--params`).
* API:
  * `GET /api/helmert/library?q&lat&lon`;
  * `POST /api/helmert/preview {epsg, reverse, epoch}`. It returns 422 for an unknown code, for `helmert` and `epsg`
    given together, or for a time-dependent entry without an epoch.
* Panel: a library select showing method, CRS pair, accuracy, area and provenance; a reverse checkbox; a coordinate-epoch
  field shown only for time-dependent entries; preview.
* `tmcrs` adds the CRSs needed by these entries:
  * ED50 / UTM 28N–38N (EPSG:23028–23038);
  * Beijing 1954 3° GK, zone-number codes EPSG:2401–2421 and CM codes EPSG:2422–2442.
* `pyproject.toml` package data includes the JSON (checked in a built wheel).

## Validation (real numbers)

* **Library vs PROJ** (same EPSG operation, `urn:ogc:def:coordinateOperation:EPSG::<code>`): 17 entries, 5 points each
  inside the area of use (85 points).
  * Maximum difference 1.58×10⁻⁹ m (EPSG:1626).
  * Geocentric entries are compared at epoch 2026.0. Shifts there: 6276 2.00 m, 7790 5.2 mm, 8049 0.36 m.
  * Reverse round trip < 1e-11°.
* **New TM CRSs vs PROJ** (8 points): maximum 2.33×10⁻⁹ m.
* **Unit checks against proj.db rows:** CH1903 rX 2.484 (uom 9113) → 0.804816″; Amersfoort rZ 9.1019 (uom 9109) µrad.
* **CLI forward EPSG:1314:** equals PROJ to 1e-12°.
* **Project transformation:** Beijing 1954 GK CM108 (EPSG:2433) Ordos points → EPSG:15918 → UTM 49N matches the step-by-step
  `transform_geographic` + TM chain to below 1 µm. The ellipsoid-mismatch and outside-area warnings are triggered as expected.
* **e2e** (panel, CGCS2000 project):
  * Library list has 17 entries.
  * EPSG:15918 preview: max shift 57.347 m, with 3 warnings (source-ellipsoid mismatch, target-ellipsoid mismatch, 4 points
    outside the Ordos basin).
  * EPSG:7790 at epoch 2026.0: max shift 2.28 mm, no warnings.
* **pytest:** see pytest.txt. `tests/test_helmert_library.py` has 30 tests (17 entries + 8 TM points + 5 others).

## Self-review / re-review (direct executor; no independent AI reviewer)

* Found during work and fixed:
  * EPSG:15918 is only valid in the Ordos basin. The first test project, near Hangzhou, was outside it, and nothing warned.
    Added the area-of-use check and warning, and moved the test project to Ordos.
  * The EPSG:15865 bbox crosses the antimeridian. The search failed and the generator placed its reference points outside
    the area. Added wrap-aware `contains()` and fixed the generator.
  * A placeholder assertion (`… or True`) was replaced with the real expectation.
  * The API silently preferred `epsg` when both were given; it now returns 422.
  * Time-dependent entries had no epoch input in the panel; added one.
  * Docs claim checked: proj.db has no transformation with Xian 1980 or CGCS2000 as source or target (Helmert, grid,
    other and concatenated tables).
* Re-review covered:
  * reverse ellipsoid swapping;
  * record fields;
  * report rendering (asserted on `/api/report.md`);
  * package data in the wheel;
  * no pyproj runtime dependency (only the build/validation script uses it).
* Limits:
  * 17 entries only, and no grid transformations (OSTN15, NTv2, …). The seven-parameter entries reach only their stated
    accuracy.
  * The area of use is a bbox, not the EPSG polygon. For example the FSU bbox also covers northern China.
  * Only part of the TM CRS family was added.
