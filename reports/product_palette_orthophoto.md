# Palette orthophoto import

Adds the previously rejected single-band uint8 palette GeoTIFF format to
`ctrlnet tiles import-orthophoto`. Palette indices are warped with nearest-neighbour
resampling, then mapped to RGB. GDAL's warped alpha retains nodata, dataset masks
and pixels outside the footprint. Valid black remains opaque without nodata/masks.
RGB/grayscale retain their existing bilinear path. GeoTIFF colour-table alpha is
not supported; use nodata/masks for transparency. No public imagery is downloaded
by the importer.

Validation evidence is in
`/workspace/ctrlnet-v08/cn_product_palette_orthophoto/`:

- `focused.log`: 16 tests pass, including palette colours, valid black, nodata,
  explicit mask, coarser tiles and footprint transparency.
- `e2e-final.log`, `browser/`: Chromium CLI-imported synthetic palette cache renders
  on dashboard, neutral editor and thesis; HTTP PNG and visible attribution checked.
- `imagery-e2e.log`, `imagery-browser/`: real Esri 12 dashboard / 15 editor tiles;
  OSM, persistence and forced network failure fallback pass.
- `independent-review-final.log`: independent Codex reviewer (gpt-6.1-sol).
- `pytest.log`: 1974 passed, 3 skipped, 2 xfailed, 8 warnings in 334.81s.
- `rgb-e2e.log`, `rgb-browser/`: RGB cache regression passes on all three maps.

The first palette browser attempt failed because the extended test tried clicking
an unavailable neutral-editor DEM control; the test now retains that assertion on
/thesis and checks palette tiles/attribution on all three routes. The failed log is
preserved. Synthetic raster tests are not reference survey validation.

Remaining P2 breadth includes 16-bit conversion, web upload, automatic zoom choice,
polar/dateline coverage and generic WMTS matrix support. This slice does not close
the product roadmap.
