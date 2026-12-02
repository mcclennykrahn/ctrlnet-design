# Explicit uint16 orthophoto display conversion

The offline GeoTIFF importer previously rejected all uint16 imagery. It now accepts
single-band grayscale or explicitly identified three-band RGB uint16 GeoTIFFs with
an explicit shared display range. The source is unchanged; only the PNG cache uses
8-bit display colours. This is a visualization conversion, not radiometric analysis.

```sh
ctrlnet tiles import-orthophoto local.tif local.mbtiles \
  --min-zoom 12 --max-zoom 16 --max-tiles 4096 \
  --display-range 0 10000 --attribution 'Source and permitted cache licence'
```

Choose LOW/HIGH from the source's radiometric specification or your intended display
contrast; the example range is illustrative. Values map linearly to 0–255, clip at
the endpoints and round to the nearest integer. The same range applies to all RGB
bands. Bilinear reprojection precedes display scaling. GDAL masks/nodata and footprint
coverage supply transparency independently of the display range, so valid black
pixels stay opaque. The range is recorded in MBTiles description metadata.

Range endpoints must be finite and satisfy 0 <= LOW < HIGH <= 65535. A range is
required for uint16 and rejected for uint8. Uint16 alpha/palette, signed/float
rasters, automatic contrast and web upload remain unsupported. Existing uint8
RGB/RGBA, gray/alpha and palette import behaviour is preserved. Existing explicit
zoom bounds, tile budget, attribution requirement and atomic no-overwrite publication
remain in force. No remote imagery is downloaded by this importer.

Validation evidence is in `/workspace/ctrlnet-v08/cn_product_uint16_orthophoto`.
Synthetic imagery tests cover scaling/clipping and valid-black/nodata/mask coverage.
Chromium checks render the generated cache on dashboard, editor and thesis pages.
Live imagery regression is recorded separately and is not reference-data validation.

Final verification: full pytest **1993 passed, 3 skipped, 2 xfailed** (8 warnings,
297.91 s); independent focused regression **40 passed**, review **PASS**. Uint16
RGB and grayscale plus existing uint8 RGB Chromium checks passed on all three pages.
Live imagery regression rendered 12 dashboard/15 editor Esri tiles and 12 dashboard
OSM tiles; persistence and forced-failure DEM fallback passed. The initial full run
was externally terminated (status 143) near 95%; its partial log is retained separately
and is not counted as a pass. The detached full rerun completed with exit code 0.
