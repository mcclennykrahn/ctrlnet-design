# product_helmert_shift_fix — Helmert preview horizontal shift = ground distance

## What
* `datum_transform.transform_project`: `max_horizontal_shift_m` and the per-row `shift_m` are now the horizontal
  ground length of the change of geodetic position, from source lat/lon to target lat/lon. Before, they were the E/N
  coordinate difference, which with a `target_crs` in another zone or projection also included the change of false
  easting and central meridian. Rows also carry `lat`, `lon`, `lat_new` and `lon_new`.
* New shared helper `geodesy.horizontal_shift_m`: local M/N radii at the mean latitude, Δλ wrapped to ±180°. The grid
  shift now uses it too (its old private helper was removed).
* Panel: new "目标 CRS" input for both Helmert previews (estimated parameters and library). The status shows
  "（源 → 目标）" and "最大水平位移（地面）", and the preview table has a "水平位移 m" column.
* docs/helmert.md documents the definition and the numbers below.

## Validation (real numbers)
* vs GeographicLib (pyproj Geod, validation venv only), 500 random points, shifts ≤ 0.005° (~550 m): max 3.8×10⁻⁷ m;
  for ≤ 0.05° (~5.5 km): 0.4 mm. The unit test uses ctrlnet's own Vincenty (`geodesic_inverse`): max 4.3×10⁻⁷ m,
  asserted < 1e-6 m. Antimeridian case: 0.0002° at the equator = 22.26 m.
* Unit test: EPSG:4547 → EPSG:4546. |ΔE| > 100 km, while the reported max shift equals the same-CRS value to 1e-9 m.
  In the same CRS, hypot(ΔE, ΔN) = shift within 0.02 m (point scale factor).
* e2e (browser):
  * Ordos library preview (EPSG:15918) in the project CRS EPSG:4547: 57.331 m. Before, the E/N-based figure was
    57.347 m because it included the projection scale.
  * With target CRS EPSG:32649: |ΔE| up to 307,629 m and the reported shift still 57.331 m (equal to 1e-6 m). The
    target-ellipsoid warning disappears, and the table cells equal `shift_m`.
* Full pytest: see pytest.txt. e2e exit 0.

## Self-review / re-review (direct executor; no independent AI reviewer)
* Checked:
  * the source lat/lon is now always computed, not only for library entries;
  * the ECEF-only path (meta.ecef) is covered by the same geocentric→geodetic step;
  * the helper's error stays below 1e-6 m up to the shifts these previews show;
  * the gridshift tests still pass with the shared helper.
* The e2e block screenshot was cluttered by the sticky header, so it now captures the preview table and the status
  line separately.
* Limits: a height change is reported separately as Δh, and the horizontal shift is measured on the target ellipsoid.
