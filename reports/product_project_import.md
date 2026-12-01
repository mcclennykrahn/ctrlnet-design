# Slice: new project from generic topology files (`ctrlnet new`)

## What changed

- `fieldio.parse_points` (CSV/JSON; aliases incl. 点号/高程/固定; E/N or x/y with explicit
  survey/math convention; m/ft/usft; per-point weighted-datum σ; all row problems listed at once).
- `fieldio.build_project`, `project_warnings`, `create_project`: validate endpoints, unique
  observation ids (auto ids never collide with given ones), store the CRS string as given
  (EPSG upper-cased; never transformed), keep design-only observations without values.
  `--overwrite` only replaces an SQLite file and removes its `-wal/-shm/-journal` sidecars.
- Observation CSV: `value` may be blank only on the project-creation path
  (`require_value=False`); `ctrlnet import` still requires values.
- CLI `ctrlnet new PROJECT --points ... [--observations ...] [--crs] [--unit] [--xy] [--overwrite]`.
- `/api/layers/geographic`: a non-EPSG CRS now gives a 400 naming the CRS instead of
  `invalid literal for int()`.
- None of the thesis editor's rules apply: point names are free text (tests use `控制点A`, `P 3`,
  `GPS-02`, letters Q/R/S/T), coordinates may be anywhere (tests use 38-zone-prefixed eastings and
  a local US-foot grid), no 117° central meridian is assumed.

## Real results

Ghilani & Wolf Example 16.2 rebuilt from two generic CSV files (letter names, US survey feet,
CRS `LOCAL`), then `ctrlnet adjust --measured`:
- before snooping: σ̂0² = 1.4819² = 2.1959, 13 dof (book 2.20, 13); χ² 28.55 > 22.36;
- Baarda w removes QTR; final σ̂0² 0.1243, 12 dof (book 0.1243, 12); Pope τ at default α: same;
- R = (1003.057, 2640.005) ft (book 1003.06, 2640.01); S (2323.063, 2638.474) vs (2323.06, 2638.47);
  T (2661.739, 1096.087) vs (2661.74, 1096.09);
- distance redundancy numbers 0.576/0.579/0.597/0.569/0.702/0.700 = book values;
  QR residual 2.46 mm = 0.0081 ft (book −0.0081, opposite sign convention).

## Known limitations

- The dashboard still falls back to the bundled sample DEM (117° area) for terrain layers of a
  project without a DEM, which is meaningless for imported projects (documented; next slice).
- No web upload for whole projects yet (CLI / library only).
- Levelling and GNSS-baseline files are not part of this import.

## Review

Self-review of the diff found: `--overwrite` would delete any file (e.g. a CSV passed by mistake)
and left SQLite WAL sidecars that could be replayed into the new file; auto ids could collide with
user ids. All three fixed, each with a test. Re-review: checked the `ctrlnet import` path still
rejects blank values (existing fieldio tests pass), the JSON alias mapping (`East`/`North`/`Name`),
and that the measured status vocabulary is `removed` (test initially used a wrong word).
