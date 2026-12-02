# Local orthophoto import

Verified gap at c68dba1: local MBTiles reading/writing existed, but there was no
GeoTIFF orthophoto import command. This bounded P2 increment adds
`ctrlnet tiles import-orthophoto source.tif output.mbtiles` with explicit zooms,
tile budget and required source/licence attribution. No online imagery is fetched
by the converter. Existing caches cannot be overwritten; only complete results
are published. Rasterio/GDAL warps per tile to preserve georeferencing, alpha and
nodata without loading the full orthophoto into memory.

The supported first slice is local uint8 RGB/RGBA GeoTIFF in a known CRS, within
Web Mercator coverage. Palette, grayscale, 16-bit scaling, polar/dateline-spanning
rasters, automatic zoom selection, and web upload are not implemented. The
4096-tile default budget is configurable. Empty tiles are omitted. Filename rules
for discovery remain letters/digits/underscore/hyphen as documented.

Both dashboard and editor now display escaped MBTiles attribution metadata in the
map corner and the licence note. Visual inspection also exposed an existing opaque
DEM layer hiding editor MBTiles: this mandatory layer is removed; DEM remains an
optional translucent overlay. Browser assertions check its absence and toggle. `/thesis` and its existing routing remain intact.

Validation evidence is recorded under
`/workspace/ctrlnet-v08/cn_product_orthophoto/` in delivery.json. Unit checks use
synthetic coordinate-aligned RGB/RGBA imagery, independent lon/lat-to-XYZ pixel
checks, nodata transparency, invalid input, budget refusal and no-overwrite checks.
Chromium runs the actual CLI importer on an explicitly synthetic geographic raster,
selects its generated cache on both maps, verifies rendered PNGs and source text,
and captures screenshots. This fixture is not claimed as real aerial photography.
Live online imagery is checked separately and its outcome recorded honestly.

Final gates: full pytest 1796 passed, 3 skipped, 2 xfailed (233.07 s); the dataset-mask /
write-failure test added after collection also passed independently. Final focused
regression: 34 passed in independent review. Independent review recorded a watcher
index FAIL during the visibility fix, corrected and re-reviewed PASS. Chromium
orthophoto and JPEG-cache regressions passed on both views; the orthophoto test
also verifies the optional editor DEM toggle. Separate live imagery check rendered
12 Esri tiles on dashboard and 15 on editor, with persistence and offline fallback
checks passing. Screenshots were visually inspected; synthetic data is labelled.
