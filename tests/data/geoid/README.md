# Geoid grid test fixtures (provenance)

| File | Source |
|---|---|
| `egm96_15_downsampled.gtx` | PROJ repository test data (`data/tests/egm96_15_downsampled.gtx`; PROJ is MIT-licensed), unchanged |
| `egm96_15_beijing_crop.gtx` | 15×16-node crop (38.5–42.0°N, 114.5–118.25°E) of `us_nga_egm96_15.tif` from https://cdn.proj.org (NGA EGM96, via PROJ-data; sha256 `db493027…`), written with `ctrlnet.geoidgrid.write_gtx` (float32, as in the source) |
| `isg_spec_example{1,2,3}.isg` | The three examples of the ISG 2.0 format specification (International Service for the Geoid), copied from the PDF; their headers state CC BY 4.0 |
| `proj_reference.json` | Undulations computed by PROJ 9.8.1 `vgridshift` (bilinear) at 3 × 200 random points: `scripts/geoid_proj_reference.py` |
