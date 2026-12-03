# Opt-in orthophoto tile-budget fitting

`ctrlnet tiles import-orthophoto SOURCE OUTPUT --auto-zoom --fit-tile-budget
--max-tiles N --attribution SOURCE_AND_LICENCE` selects the highest complete
planned pyramid that fits the budget. Without the new flag, oversized native
pyramids still fail. Explicit zoom requests reject the flag.

CLI JSON discloses the native target, selected level, whether resolution was
reduced, and actual saved zoom bounds. MBTiles metadata records the budget and
selection. Transparent/sub-pixel footprints can still fail rather than publish
an empty cache. No source imagery changes or network downloads are involved.

Validation evidence: `/workspace/ctrlnet-v08/cn_product_zoom_budget/`.
Independent final review found no actionable regressions; 57 orthophoto tests
passed. Focused tile/source regression: 105 passed. Chromium exercised automatic
and budget-limited imports on dashboard, editor and thesis, overview loading and
honest below-coverage DEM fallback. The budget fixture selected zoom 3 instead of
native zoom 4 and wrote 10 tiles within a 16-tile planning ceiling. Fixtures are
synthetic, not reference accuracy data. Separate live Chromium checks rendered
12 dashboard / 15 editor Esri tiles and 12 OSM tiles, with persistence and forced
failure fallback. Screenshots are retained alongside logs. Final full pytest: 2250 passed, 3 skipped, 2 xfailed, 16 warnings in
644.58 seconds. The initial full run retained an already-corrected test-fixture
assertion loaded before the correction; it is preserved as failed attempt evidence.

Remaining roadmap breadth includes web upload, additional raster types/coverage
merging, projected WMTS matrices, broader measured-workflow validation, CI and
report/documentation completeness. This increment does not close P1/P2.
