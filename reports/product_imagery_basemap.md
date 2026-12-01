# Product P2 slice: real imagery basemap beside DEM — review note

Scope: dashboard + editor basemap switcher with Esri World Imagery / OSM / DEM / MBTiles,
DEM hillshade as translucent overlay, per-project remembered choice, honest tile status and
offline fallback (MBTiles covering the view, else DEM), attribution + licence notes,
optional user XYZ sources via `CTRLNET_BASEMAP_SOURCES`. Docs: `docs/basemaps.md`.

Evidence (Chromium, live network from the dev machine, 2026-11-30):
`scripts/test_imagery_basemap_e2e.py` PASS — dashboard rendered 12 Esri World Imagery tiles
and 12 OSM tiles, editor 15 Esri tiles; choice + overlay restored after reload; with the
Esri host blocked both pages fell back to offline DEM and the status said "全部 N 个瓦片请求失败，已回退离线 DEM".
Existing UI scripts `test_document_alignment_e2e.py`, `test_document_alignment_batch2_e2e.py`,
`test_basemap_status_visual_e2e.py` PASS; `test_document_alignment_third_e2e.py` fails at the
undo/redo toast step both before (eefafb6) and after this change — pre-existing, unrelated.

Self-review (Grok Bot, independent pass over the diff):
- Correctness: first pass found the fallback ran synchronously inside Leaflet's `load`
  event, which then dereferenced `layer._map` (page error `_fadeAnimated` of null) — fixed by
  deferring settlement; watchers now detach their listeners on cancel. The editor no longer
  reports "loaded" when all tiles failed. Re-review: PASS.
- Security: labels/notes rendered via textContent/Option; custom attribution HTML-escaped;
  custom URLs https-only with strict charset; no server-side fetch/proxy; no keys in repo.
- Licensing: Esri attribution matches the service copyrightText plus "Powered by Esri";
  terms links for Esri and OSMF tile policy; no tile caching or bulk download added.
- Regressions: offline DEM stays the default; `/thesis` works; source ids `road`/`satellite`
  unchanged (order now imagery first, test updated); full pytest suite green.
Known limits: preference is per browser (localStorage), not stored in the project file;
orthophoto GeoTIFF → MBTiles import UI not done yet (library `image_to_mbtiles` exists).
