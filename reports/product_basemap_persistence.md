# Product slice: basemap choice persisted in the project file

Date: 2026-11-30 (UTC-8). Base: 32016b4.

## What changed
- `webmap/basemaps.py`: `normalize_basemap_preference` (ids `offline` / `warped-dem` /
  `mbtiles:<name>` / catalogue id, `demOpacity` 0–100, `demOverlay` bool; unknown keys dropped).
- `store.update_project_metadata(path, patch)` (top-level merge, `None` deletes, refuses `datum`
  because it feeds the adjustment); snapshot hashes unchanged.
- Dashboard: `PUT /api/project/basemap` writes `projects.metadata_json.basemap`; `GET /api/project`
  returns `basemap_preference`; `app.js` loads file preference over localStorage and persists user
  changes (debounced) to both.
- Editor: `basemap_preference` in the draft, saved projects and exported/imported JSON;
  `PUT /api/thesis/basemap`; not an undoable edit and undo/redo keep the current choice; invalid
  values in imported JSON are dropped; loading another saved project applies its choice.
- `basemaps.js`: `mergePreference`, `makePersister`.
- Tests `tests/test_basemap_persistence.py` (6); e2e `scripts/test_basemap_persistence_e2e.py`;
  docs/basemaps.md and README updated.

## Evidence
- e2e: dashboard choice `road` + opacity 60 % written to the SQLite file and restored in a fresh
  browser context with empty localStorage; editor `satellite` + DEM overlay restored the same way
  (live Esri tiles in the screenshot). Existing imagery e2e re-run PASS (fallback does not overwrite
  the choice).

## Self-review / re-review
- Checked validation rejects path-like and markup ids, NaN and out-of-range opacity; 422/400 codes.
- Checked that a tile-failure fallback calls `activate` without `user`, so nothing is persisted.
- Checked other project metadata (terrain, datum) is preserved and the snapshot hash is unchanged.
- Limit: the dashboard PUT merges with the server's in-memory metadata; concurrent writers to the
  same file from other processes are last-writer-wins for this key.
