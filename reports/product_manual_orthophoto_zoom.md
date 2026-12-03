# Manual orthophoto zoom coverage

Manual GeoTIFF imports record the minimum and maximum zoom levels that actually contain visible tiles. The dashboard, project editor, and thesis example display those stored bounds. The bounds describe the outer levels of the cache. Individual tiles can still be missing because of the raster footprint, transparency, or nodata.

When a requested overview contains no visible pixels, the web map can still request tiles at that level and report missing coverage. The same DEM fallback applies when the selected cache cannot serve the view.
