# Slice: dashboard for projects without a DEM (no sample-DEM fallback)

## Problem

`ProjectStore.dem_path` fell back to `data/sample/dem_sample.tif` (Beijing Xishan, UTM 50N) for any
project without terrain metadata. A project created with `ctrlnet new` (e.g. Ghilani's network on a
local US-foot grid) was drawn with 748 KB of unrelated hillshade/contour layers, terrain endpoints
sampled the wrong terrain, and `/api/registration/demo` answered 500 (that demo only exists beside
the sample project). The 500 also aborted dashboard boot after the registration step.

## Change

- `ProjectStore.has_dem` (true only when `metadata.terrain.dem.path` is set), `NoDEMError`
  (→ 409 via an app-level handler), `NoRegistrationDemoError` (→ 404), `native_bounds()`
  (DEM bounds, or padded point extent).
- `build_layers(project, None, bounds=..., crs=...)` returns only observations/ellipses/points
  with `"dem": false`; summaries carry `dem.available`.
- Geographic view skips warps whose source is missing; `/api/tiles` bounds and offline-tile
  overlays use `native_bounds()`; point info returns `elevation_m: null` without a DEM.
- Dashboard (`app.js`): subtitle and footer show the project CRS and "无 DEM" (footer CRS/DEM text was
  hard-coded to EPSG:32650 / Copernicus); hillshade/contour toggles and the reprojected-DEM basemap
  are disabled; terrain status and profile clicks show an inline note instead of an error;
  missing registration demo disables its controls instead of breaking boot.
- The demo project is unchanged (it names its DEM): same layers, same endpoints.

## Verification

- `tests/test_dem_less_dashboard.py` (9): layers/bounds, 409 for profile/overlay/warp/terrain
  contours+hillshade, 404 registration, measured + tiles still work, demo keeps its DEM.
- `scripts/test_dem_less_project_e2e.py` (Chromium, `/usr/bin/google-chrome`): builds Ghilani 16.2
  with `ctrlnet new`, serves it: subtitle `Ghilani 16.2 · 基准方案 · CRS LOCAL · 无 DEM`, 4 point
  markers, 0 hillshade rasters, terrain controls disabled, no error banner, no 5xx, profile click
  shows the note; measured panel: QTR removed, 12 dof, σ̂0² 0.1243.
- Demo regressions in Chromium, all PASS: measured panel, field IO, basemap persistence, imagery
  basemap, status footer, registration (2 scripts), dashboard visual, terrain notice.
- Full pytest 1356 passed, 3 skipped, 2 xfailed (Python 3.13).

## Found, not fixed (pre-existing)

- `import ctrlnet.webmap.app` creates the module-level `app = create_app()` against
  `data/sample/demo_project.sqlite` and writes to it (200 704 → 225 280 bytes), also at commit
  9d28ccd. This is the source of the recurring `demo_project.sqlite` churn. pytest is unaffected
  (CI guard holds); e2e scripts that do not use `isolated_environment()` and plain imports dirty it.
- `/opt/ungoogled-chromium/chrome` is gone after the box replacement; ~100 e2e scripts hard-code it
  (the new and the field-IO/measured/basemap ones honour `CTRLNET_CHROME`).

## Review

Self-review found the exception handler first inserted inside the multi-line `FastAPI(...)` call
(fixed before running), the summary consumed by the subtitle lacking `available` (fixed; e2e caught
it), and the reprojected-DEM basemap crashing on `xyzLayers.hillshade` being undefined (guarded).
Re-review: checked the demo project path end to end in 9 Chromium regressions and the package
round-trip tests (projects with `dem_path` keep their DEM).
