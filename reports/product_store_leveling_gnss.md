# Projects with levelling and 3-D GNSS networks — review note

Scope: the project store, import, design pre-analysis, measured panel, report and exports now hold
levelling (`leveling`) and 3-D GNSS baseline (`gnss3d`) networks next to planar ones. Each network type
is adjusted **separately** (no shared unknowns); a combined hybrid adjustment is a separate slice.

## What changed

* **Store** (`store.py`): new observation kinds + aliases, validated in `_observation_model_data`
  (levelling σ from `sigma_mm` | `length_km`×`sigma_per_km_mm` | `n_stations`×`sigma_per_station_mm`;
  GNSS full 3×3 covariance as 6 upper elements, 3×3, `sxx…szz` or diagonal `sigma_x/y/z_mm`).
  Points keep H in `elevation_m`; `metadata.fixed_h`, `metadata.ecef`, `metadata.h_ell`, `metadata.fixed_3d`.
  Snapshots get `heights` / `ecef` sections and `network.kind` such as `gnss3d` or `planar+leveling` **only when
  such observations exist**; then the planar model holds only points used by planar observations.
  Planar-only snapshots are byte-identical to before (demo sample freshness test still passes, sha e1173537ee2a).
  `DATABASE_VERSION` unchanged (data live in existing JSON columns).
* **Design** (`_result_from_snapshot`): planar result as before + `components.leveling/gnss3d` from
  `design_leveling` / `design_gnss3d` (σH, σXYZ/σENU, r_i, MDB, labels). Summary: `network_kind`,
  `max_sigma_H_mm`, `max_sigma_3d_mm`, `*_dof`. A component that cannot be designed (no height datum, …)
  becomes `{"error": …}` + `summary.component_errors` instead of a 500.
* **Measured** (`measured.py`): `_adjust_mixed_payload`. The planar result stays at top level when planar
  observations exist; `components` lists the levelling and GNSS results, and `network_types` names the parts.
  Robust estimation stays planar-only, with an explicit note. Missing values give 422 with ids.
  Weighted height points (`sigma_h_mm`) are **refused with a clear message**. Reason: the measured
  adapter's constraint target would be the propagated approximation, not the known H.
* **Import** (`fieldio.py`): CSV/JSON rows for both kinds, point columns `fixed_h`, `ecef_x/y/z`, `lat/lon/h_ell`,
  `fixed_3d`; points may omit E/N when geodetic → `fill_planar_from_geodetic` (TM via new `ctrlnet.tmcrs`, no
  pyproj: WGS84 UTM, CGCS2000 3° with/without zone prefix; else local ENU under LOCAL, refusing mixed frames).
  Warnings: no `fixed_h`, no `fixed_3d`, GNSS points without coordinates, weighted heights.
  `create_project` summary gains `fixed_h` / `fixed_3d` / `planar_from_geodetic`.
* **Exports**: points CSV adds H/XYZ/σ columns only when components exist (planar header unchanged);
  obs-CSV levelling rows + GNSS `id.X/.Y/.Z`; GeoJSON/DXF lines (`OBS_LEVELING`, `OBS_GNSS3D`).
* **Report**: §5.x design tables per component, §12 measured component sections; `measured_report_markdown`
  (panel MD download) sections per network type.
* **Web**: the measured panel renders one section per network type, plus grouped table rows. GNSS residuals
  appear as ΔX/ΔY/ΔZ, with the statistic shown as the max |w|. The map draws levelling (orange dashed) and
  GNSS baselines (purple). Height/3-D datum points count as control in height/3-D-only projects.
  Popups and the inspector show dh or ΔXYZ, r_i/MDB, and σH or σ3D/σU. Top stats show max σH / σ3D
  (mp only when a planar part exists). The import hint lists the new columns.

## Numbers (real runs)

* GNSS project (Ghilani & Wolf §17.8 via `create_project`, ECEF points, CRS LOCAL → local ENU): measured
  dof 27, σ̂0 0.78328 (σ̂0² 0.6135 = book), vᵀPv 16.5651; all unknown XYZ within 1e-5 m of the book and
  σXYZ equal at 0.1 mm. Design: max σ3D 14.83 mm, min r 0.446, Σr = 27.
* Levelling project (Example 12.1): heights 448.10871 / 453.46847 / 444.94361 (book 448.1087 / 453.4685 /
  444.9436), σ̂0 0.6512, vᵀPv 1.27212 (book's own inconsistency documented in the reference file).
  Design max σH 4.048 mm, Σr = 3. Browser import of a +40 mm blunder on AB: χ² 22.13 > 7.81 rejected,
  w-test removes AB (4.63 > 3.29), final χ² 0.69 < 5.99, dof 2, σ̂0 0.586.
* Mixed project (labelled composite: Example 16.2 planar + 12.1 levelling relabelled onto Q/R/S/T, US ft):
  planar part removes QTR, dof 12, σ̂0² 0.12434 (book 0.1243), R/S/T = (1003.057, 2640.005),
  (2323.063, 2638.474), (2661.739, 1096.087) usft vs book (1003.06, 2640.01), (2323.06, 2638.47),
  (2661.74, 1096.09); levelling part reproduces 12.1 exactly.

## Tests / evidence

* `tests/test_store_leveling_gnss.py` (20 tests) + builders `tests/mixed_fixtures.py`.
* `scripts/test_network_projects_e2e.py`: real uvicorn + Chromium per project. It covers the panel
  import, the measured run, section/row/number checks, the line kinds on the map, the control points,
  the top stats, the inspector after a baseline click, 5 downloads, `/api/report` 200, and no page
  errors. It writes 9 screenshots.

## Self-review / re-review findings (fixed before commit)

1. `/api/project` 500 on a GNSS project whose points have only E/N (`sigma_ENU_mm` KeyError) → optional.
2. `/api/project` 500 on a levelling project without `fixed_h` (design raised) → component error, report says
   "无法计算", measured 422.
3. Docs and warnings claimed weighted heights work; the engine path would use the wrong constraint target.
   Now refused explicitly in design, measured, warning and docs.
4. Reliability table labels showed `None` → design rows carry `label`.
5. Report on non-planar projects 400/500 (`_snapshot_network`, missing `converged`) → fixed earlier in the slice.

## Known limits

* Network types do not share unknowns. Planar E/N of levelling/GNSS points are display-only; GNSS
  heights are not converted to normal heights.
* Mixed planar projects show `min r_i` −0.000 when the planar part contains the zero-redundancy azimuth
  (pre-existing planar behaviour).
* No ezdxf / pandoc on the box: those two optional checks stay skipped.
