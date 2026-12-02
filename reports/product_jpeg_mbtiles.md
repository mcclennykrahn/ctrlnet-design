# Offline JPEG MBTiles

Candidate: cn_product_jpeg_mbtiles. New bounded P2 increment after the closed
partial-tile-timeout delivery dd9a4ed. Initial tree clean, HEAD matched origin/main.

Verified gap: MBTiles.put_tile required PNG, export_xyz always wrote .png, and
/tiles served every external payload with image/png. JPEG imagery caches therefore
had incorrect HTTP MIME and export suffixes and could not use the cache writer.

The writer now supports homogeneous 256px PNG/JPEG archives, updates format metadata
for empty archives, and rejects mixed-format inserts. HTTP serving and XYZ export
identify actual image payloads independently of external format metadata. JPEG bytes
are preserved with image/jpeg and .jpg respectively. Existing compatible URLs are
unchanged. Corrupt/unsupported images return 422, allowing existing tile-failure UI
to describe failure honestly. External non-256 PNG/JPEG archives remain supported.

Independent review initially found an external 512px compatibility regression;
size-independent reads fixed it, and re-review passed. Tests cover both external
512px formats, metadata mismatches, corrupt/vector-like payloads, homogeneous writes,
byte preservation and endpoint MIME. Chromium exercised dashboard/editor JPEG caches
with explicitly synthetic blue tiles, plus live Esri imagery and offline fallback.
Live imagery evidence rendered 12 dashboard / 15 editor tiles; synthetic cache
screenshots do not depict real-world imagery. No public-service bulk download.

Evidence and final regression results are recorded in
/workspace/ctrlnet-v08/cn_product_jpeg_mbtiles/delivery.json.

Remaining: orthophoto GeoTIFF import is absent (code search for orthophoto found no
implementation); no capability is claimed for this round. WMTS capabilities/matrix
support beyond configured XYZ-style URL templates remains open. P1 breadth, P3
neutral editor, P4/P6/P7 completeness, P5 CI/release and P8 engine gaps remain as
recorded in the project manifest. Thesis and scenario-consensus behavior unchanged.
