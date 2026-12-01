# Product slice: field observation import + CSV / GeoJSON / DXF export

Date: 2026-11-30 (UTC-8). Base: 59888dd.

## What changed
- `src/ctrlnet/fieldio.py`: parsers for generic CSV (aliases, `,`/`;`/tab, DMS/deg/gon/rad,
  m/ft/usft/mm), project-format JSON and a Leica GSI-8/16 subset (setups 11+84/85, pointings
  21/22/31/32, face-II reduction, averaging repeated pointings, unit digits); merge (id, then kind +
  endpoints; id/endpoint conflicts rejected) or replace into a scenario via `update_observations`;
  exports `csv`, `obs-csv`, `geojson`, `dxf` (R12 ASCII, layered).
- CLI `ctrlnet import FILE --project [--scenario] [--format] [--mode] [--a-mm --b-ppm --sigma]`;
  `ctrlnet adjust --measured --format csv|obs-csv|geojson|dxf`.
- Web `POST /api/observations/import` (JSON body with file text; 422 parse/unknown point, 409 locked
  scenario or version conflict, 413 > 5 MB); `GET /api/adjust/measured?format=csv|obs-csv|geojson|dxf`;
  `ProjectStore.reload()` after import.
- Dashboard: import block (file, format, merge/replace) and export links in the measured panel.
- Tests `tests/test_fieldio.py` (13; the ezdxf one skips when ezdxf is absent);
  e2e `scripts/test_field_io_e2e.py`; `docs/field_io.md`; README bullet.

## Evidence (real runs)
- Ghilani Example 16.2 imported as a field CSV (distances in US survey feet, angles DMS) adjusts to
  reference variance 0.1243 with QTR removed; coordinates equal the book's scaled to metres about Q.
- Synthetic GSI-8 and GSI-16 (face I + II, slope distances, 3 setups) import → adjustment recovers
  free points within 2 mm, no false removals.
- Chromium e2e on the demo project copy: 76 observations imported (76 updated, 0 added) from a CSV
  with seeded noise + a 60 mm blunder on `dem-all-d1`; adjustment removes exactly `dem-all-d1`,
  σ̂0 0.974, dof 65; all four exports download (511 / 6339 / 44883 / 18620 bytes).
- DXF read with ezdxf (separate throwaway venv): AC1009, 31 LINE / 4 POINT / 4 TEXT, audit 0 errors.

## Limits
- GSI parser tested on files generated from the Leica word layout, not on real instrument dumps; codes,
  heights, ppm and reflector constants ignored. One orientation unknown per station name.
- No levelling import (projects are planar). No SDR/Trimble/Topcon formats.
- GeoJSON uses planar project coordinates (not RFC 7946 WGS84); legacy `crs` member when CRS set.
- Map layers do not refresh after import until the page is reloaded (status text says so).

## Self-review / re-review
- Found and fixed: CSV hint overflowing the panel (wrap); id matches with different endpoints were
  silently overwriting another observation's value → now a listed conflict, nothing written.
- Checked: unknown stations rejected before any write; the scenario version is bumped (cache keys
  change through the input hash); the import endpoint does not touch the file system beyond the
  project DB; filename in Content-Disposition is sanitised; DXF text is ASCII-escaped.
