# Uint16 alpha orthophoto import

Candidate: `cn_product_uint16_alpha`, based on `d49ba24`.

Verified gap: `orthophoto_to_mbtiles` explicitly rejected all uint16 alpha bands,
although its existing warp/conversion path already kept uint16 coverage separate
from radiometry. This delivery accepts gray+alpha and RGBA with an explicit
`--display-range LOW HIGH`. The PNG cache can be selected on dashboard, neutral
editor and the preserved thesis page.

Colour uses the supplied contrast range; opacity uses 0–65535 independently.
Tests check exact zero/quarter/half/full alpha, contrast independence, lower-zoom
footprint transparency, unchanged source bytes, missing-range/empty-output cleanup,
and rejection of ambiguous nodata/mask combinations. GDAL ignored independent
mask/nodata definitions with an existing alpha band in initial experiments, so
these combinations are rejected with instructions to merge coverage into alpha.
The initial overbroad mask guard also rejected alpha-derived masks; tests caught
that and the guard now distinguishes alpha-derived from independent masks.

Evidence is under `/workspace/ctrlnet-v08/cn_product_uint16_alpha/`:

- `focused.log`: orthophoto/MBTiles regression, including final cleanup test.
- `independent-review.md`, `reviewer-focused.log`: independent review and tests.
- `rgb-e2e.log`, `gray-e2e.log`, corresponding `*-browser/`: synthetic uint16
  RGBA/gray+alpha Chromium checks on dashboard, editor and thesis.
- `uint8-e2e.log`, `uint8-browser/`: existing uint8 RGB regression.
- `imagery-e2e.log`, `imagery-browser/`: live Esri tiles (12 dashboard, 15 editor),
  OSM (12), persisted settings and forced DEM fallback. Synthetic orthophotos
  are explicitly labelled and make no real-world accuracy claim.
- `pytest.log` / `pytest.exit`: full-suite result; `delivery.json` records the
  final counts and collection limit. Initial interrupted/failed checks retained
  separately, never counted as passing runs.

Remaining P2 breadth includes alpha plus independent coverage definitions,
uint16 palettes, signed/float conversion, automatic contrast/zoom, web upload,
polar/dateline footprints and projected WMTS matrices. P1/P3+ roadmap remains open.
No topology features, thesis-file deletions or sample-database changes.
