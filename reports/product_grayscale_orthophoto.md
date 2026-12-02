# Grayscale orthophoto import

The local orthophoto CLI previously rejected single-band grayscale imagery. It now
accepts uint8 gray and gray+alpha GeoTIFFs as well as existing RGB/RGBA inputs.
GDAL warps intensity and coverage; output PNG tiles repeat intensity into RGB and
preserve the separate alpha channel. Valid black is opaque unless nodata, mask or
alpha specifies otherwise. No stretching or automatic radiometric scaling occurs.

Use the existing `ctrlnet tiles import-orthophoto` command with explicit zooms,
tile budget and required source/licence attribution; see `docs/basemaps.md`.
Palette and 16-bit data remain unsupported. Existing atomic publication, no-overwrite,
Web Mercator footprint restrictions and local-only input rules are unchanged.

Validation evidence is under
`/workspace/ctrlnet-v08/cn_product_grayscale_orthophoto/`:
- Focused regression: 32 passed, including exact intensity, valid black, nodata,
  dataset mask, partial alpha, palette rejection and existing RGB/RGBA checks.
- Independent review PASS, including a separate geographic reprojection check.
- Chromium grayscale import: 177 synthetic tiles generated; dashboard and editor
  each rendered a tile as image/png, showed attribution and had no page errors.
  Screenshots represent synthetic fixtures, not survey or satellite source imagery.
- Separate live Chromium regression: Esri imagery rendered 12 tiles on dashboard
  and 15 on editor; OSM rendered 12. Persistence and forced-offline fallback passed.

Full pytest: 1821 passed, 3 skipped, 2 xfailed, 8 warnings in 528.39s
with OPENBLAS_NUM_THREADS=1 and OMP_NUM_THREADS=1. An earlier default-thread
run was interrupted in NumPy matrix inversion; its log is retained and is not
a full-suite pass. Commit/push status is recorded in delivery.json. This
increment does not certify completion of the whole P1/P2 roadmap. Remaining P2
breadth includes palette/16-bit conversion, web upload, automatic zoom selection,
coverage workflows and general WMTS matrix support. Existing measured adjustment
and VCE deliveries are closed; further P1 gaps require verification in code.
