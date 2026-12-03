# Explicit-range floating-point orthophoto import

`ctrlnet tiles import-orthophoto survey.tif survey.mbtiles --auto-zoom --display-range -1 1 --attribution "Your imagery source and licence"`

Local georeferenced float32/float64 grayscale and RGB GeoTIFFs now use the same bounded, atomic MBTiles import as integer imagery. An explicit finite increasing range is required, within the source dtype, with finite span. One range applies to every color band: values are clipped, linearly scaled to 0–255 and rounded. The source file is unchanged. There is no automatic contrast estimation or public-service scraping.

Nodata, masks and areas beyond the footprint retain transparent coverage. Any output pixel with a non-finite color sample is transparent. Bilinear reprojection can spread invalid samples into neighboring output pixels; declare source nodata/masks for intended holes. Floating-point alpha is rejected: use nodata or a mask instead. Integer and palette support remains available.

Imported caches appear alongside DEM/imagery on dashboard, editor and optional thesis maps, using existing attribution, stored-zoom coverage and honest fallback behavior. Automatic zoom and tile budgets retain their existing semantics.

Validation uses synthetic fixtures, not a published accuracy reference: float32/64, grayscale/RGB, clipping, fractional values, nodata/masks, non-finite samples, invalid ranges and unsupported alpha; Chromium cache rendering and missing-overview fallback. Real online imagery evidence, if recorded, is separate from the synthetic cache checks. No positioning accuracy claim is made.

Still open: floating alpha, alpha combined with separate masks/nodata, per-band ranges, automatic contrast, web upload, polar/dateline coverage and projected WMTS matrix sets. Broader P1–P8 roadmap remains open.
