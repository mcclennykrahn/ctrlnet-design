# Orthophoto alpha coverage validation

Candidate: `cn_product_alpha_coverage`, based on `902e93e`.

A pre-fix synthetic RGBA probe found that uint8 alpha plus an independent mask
or nodata produced opaque pixels in invalid regions. The importer already
rejected these combinations for uint16, but uint8 bypassed that guard.

Both bit depths now reject the ambiguous combination before creating any cache,
with instructions to merge coverage into alpha. This is an explicit limitation,
not coverage-merging support. Supported gray+alpha and RGBA imports retain
zero/quarter/half/full opacity; uint16 display contrast stays independent of alpha.
Tests also check lower-zoom footprint transparency, unchanged source bytes and
absence of partial output on rejection.

Evidence: `/workspace/ctrlnet-v08/cn_product_alpha_coverage/` contains the pre-fix
pixel probe and failing regression, focused/full pytest results, independent
review, and Chromium screenshots/logs for synthetic orthophotos and live imagery.
`delivery.json` records the completed checks and exact results. Integrated full pytest: 2236 passed, 3 skipped, 2 xfailed (16 warnings); focused upstream/imagery regression: 74 passed. Independent review passed with 62 focused tests. Final Chromium checks passed on dashboard/editor/thesis; live Esri rendered 12 dashboard and 15 editor tiles, OSM 12, and forced DEM fallback passed. The earlier incomplete full-suite log is retained and is not counted as a pass. No map UI was
changed. Synthetic fixtures do not establish real-world positional accuracy.

Remaining P2 work includes merging independent coverage into alpha, web upload,
automatic zoom/contrast, other raster types/footprints and projected WMTS matrices.
The wider P1/P3+ product roadmap remains open. Thesis files, frozen topology
features, and the sample database are preserved.
