# Signed 16-bit local orthophoto import

The local GeoTIFF importer now accepts `int16` grayscale and RGB imagery with
an explicit display range. This permits offline imagery with negative sample
values without an external conversion step. The source is unchanged.

```sh
ctrlnet tiles import-orthophoto survey.tif survey.mbtiles \
  --auto-zoom --display-range -1000 1000 \
  --attribution 'Your survey source and permitted use'
```

Values at LOW map to 0, HIGH to 255; values outside the range are clipped.
The range must be finite, increasing and within -32768 through 32767 for int16
(0 through 65535 for uint16). Nodata and independent masks control transparency;
coverage is not scaled using the display range. The same range applies to all
color bands. Signed alpha bands are rejected: use nodata or a coverage mask.
Existing uint8/uint16 workflows, tile budgets and no-overwrite publication remain.

Tests use synthetic georeferenced fixtures and check negative samples, midpoint,
clipping, grayscale/RGB, nodata/masks, overview transparency, invalid ranges and
signed-alpha rejection. The Chromium harness has an `CTRLNET_E2E_INT16=1` mode
for dashboard, editor and optional thesis map checks. It does not establish
real-world image or survey accuracy. Run evidence is recorded in
`/workspace/ctrlnet-v08/cn_product_signed_orthophoto/`.

Floating-point conversion, automatic contrast, web upload, alpha plus separate
mask merging, polar/dateline footprints and projected WMTS matrix sets remain
outside this slice. Thesis content is preserved; it is not the product acceptance
criterion.
