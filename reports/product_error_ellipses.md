# product_error_ellipses — point / relative error ellipses (standard + 95 %) exported to CSV, GeoJSON, DXF

## What
* `src/ctrlnet/ellipses.py`:
  * exact F(α; 2, ν) quantile;
  * confidence factor: √(2F) with a posteriori σ̂0, √χ²₂ otherwise;
  * standard ellipse from a 2×2 covariance (Ghilani t convention);
  * ellipse outline;
  * `planar_ellipses`: points, relative ellipses for observed pairs, optional c + ppm·D tolerance check.
* Planar measured adjustment: the result gets `ellipses` (confidence 0.95, factor, method, points, relative). Point rows
  get `cov_EN_mm2`, the standard ellipse and the 95 % ellipse. The cache options gain `ellipses: 1`, so older cached
  results are recomputed.
* Exports:
  * `csv`: the point table gets ellipse columns;
  * new `ellipse-csv`: point and relative ellipses;
  * `geojson`: true-size ellipse polygons (standard and 95 %), with the relative ellipses in the metadata;
  * `dxf` R12: closed POLYLINEs on layers ELLIPSE_STD, ELLIPSE_95 and ELLIPSE_REL95, using a power-of-ten
    exaggeration that is written on the drawing.
  * Available in the CLI (`--format ellipse-csv`) and the API format pattern. The panel UI is unchanged.
* Docs: `docs/field_io.md`, new section.

## Validation (real numbers)
Ghilani & Wolf (2006) §14.5 trilaterated quadrilateral adjusted by ctrlnet (5 distances, unit weights, dof 1):

| | ctrlnet | published |
|---|---|---|
| S0 | 0.13590536 | 0.135905 |
| Wisconsin t / Su / Sv (ft) | 150.8785° / 0.2462 / 0.1010 | 150°53′ / 0.25 / 0.10 |
| Campus t / Su / Sv (ft) | 7.6215° / 0.2726 / 0.0981 | 7°37′ / 0.27 / 0.10 |
| Wisconsin 95 % (c 19.975) | Su 4.918 / Sv 2.017 | 4.99 / 2.00 |

* The book's 95 % values multiply the rounded Su 0.25; the unrounded Su 0.2462 × 19.975 gives 4.918.
* Adjusted coordinates and Sx/Sy match the published listing to 0.001 ft / 5e-5 ft.
* Wisconsin's eigenvalues match §19.7 (0.55222 / 3.28129) to 1e-5. §19.4 (t 37°52′, Su 0.036, Sv 0.008) matches.
  Table 19.2 F values (dof 1–60) match to 0.006. The xyHt example gives c = 3.73 at dof 4.
* Relative ellipses: Campus–Wisconsin a 0.2026 ft, b 0.1293 ft, t 64.70°, a95 4.046 ft (1119 ppm). These were
  checked against the book's full Qxx (C_ii + C_jj − C_ij − C_ji) to 1e-4 relative. Lines to fixed points equal the
  point ellipse.
* DXF exaggeration ×100 for this network. ezdxf (validation venv only) reads it with 0 audit errors: 9 closed
  72-vertex POLYLINEs (2 standard, 2 at 95 %, 5 relative).
* Tests: `tests/test_ellipses.py`, 6 tests. Full pytest: see pytest.txt. There is no e2e, because the UI is unchanged.

## Self-review / re-review (direct executor; no independent AI reviewer)
* Checked:
  * the t convention against all three book examples (it is the u-axis azimuth, clockwise from north);
  * the F-vs-χ² switch when dof = 0;
  * removed observations are excluded from the relative pairs;
  * the angle contributes both arms;
  * fixed points have zero covariance;
  * the result cache key changes, so no stale results without ellipses are served;
  * GeoJSON is true size, and the DXF scale is stated on the drawing.
* Limits: planar measured results only. The levelling, GNSS and hybrid exports have no ellipse geometry yet, though
  the hybrid result already lists point ellipses. No 3-D ellipsoids. The tolerance check is available in the API
  (`planar_ellipses`) but not yet as a CLI/panel option.
