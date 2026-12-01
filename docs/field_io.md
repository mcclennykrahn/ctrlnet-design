# Field observation import and result export

Module `ctrlnet.fieldio`; CLI `ctrlnet import` and `ctrlnet adjust --measured --format ...`;
web `POST /api/observations/import` and `GET /api/adjust/measured?format=...`; dashboard panel
**实测平差 · 粗差探测 → 导入外业观测**.

## Import

```bash
ctrlnet import field.csv --project proj.sqlite [--scenario base] [--mode merge|replace]
ctrlnet import day1.gsi  --project proj.sqlite --a-mm 2 --b-ppm 2 --sigma 1
```

* **merge** (default): each imported observation is matched to the scenario by `id`, then by kind
  + endpoints (distances in either direction); its value (and any prior given in the file) is
  written; unmatched observations are appended. **replace**: the file becomes the scenario's
  observation list. Either way the scenario gets a new version (draft scenarios only).
* All stations must already exist in the project; unknown names are listed and nothing is written.

### Generic CSV

Header row required; comma, semicolon or tab separated; `#` comment lines ignored.

| column | aliases | meaning |
|---|---|---|
| `type` | `kind` | `distance`, `angle`, `direction`, `azimuth` |
| `id` | `name` | optional observation id |
| `from` | `station`, `at`, `occupied` | instrument station (angle: the vertex) |
| `to` | `target`, `foresight`, `sighted` | target (angle: foresight) |
| `backsight` | `rear`, `bs` | angle backsight |
| `value` | | observed value |
| `unit` | | distances `m` (default), `ft`, `usft`, `mm`; angles `dms` (default), `deg`, `gon`, `rad` |
| `sigma` | `sigma_arcsec` | angular prior σ (″) |
| `a_mm`, `b_ppm` | `sigma_mm` | distance prior a + b·ppm |

DMS accepts `38 48 50.7`, `38-48-50.7`, `38°48'50.7"` and packed `38.48507` (ddd.mmss).
Angle value = azimuth(station→foresight) − azimuth(station→backsight).

### JSON

`[{...}]` or `{"observations": [...]}` in the project observation format (`kind`, `from`/`to`,
`station`/`target`, `backsight`/`foresight`, `value_m`, `value_deg`/`value_rad`, priors).

### Leica GSI-8 / GSI-16 (subset)

* Setup: a block with word 11 (station name) and words 84/85 (station E/N), no word 21.
* Pointing: a block with 11 (target), 21 (Hz), optionally 22 (zenith), 32 (horizontal distance) or
  31 (slope distance, reduced by sin(zenith)).
* Face-II pointings (zenith > 180°) are reduced to face I; repeated pointings to one target in a setup
  are averaged (circular mean for Hz).
* Output: `direction` observations (the adjustment solves one orientation unknown per station
  name, so re-occupying a station with a new zero shares one orientation — import such setups into
  separate scenarios or use angles) and `distance` observations.
* Units from the word-info unit digit: distances 0 / 6 / 8 = m (1 / 0.1 / 0.01 mm), 1 / 7 = int. ft
  (1/1000, 1/10000); angles 2 = gon, 3 = decimal degrees, 4 = DDDMMSSs, 5 = mil.
* Not handled: codes/attributes (41–49), target/instrument heights, atmospheric ppm (word 51),
  reflector constants, levelling records. Verify against your instrument's export settings: the
  parser was tested on GSI generated from the Leica word layout, not on files from a real instrument.

Levelling formats are not imported: projects hold planar networks only.

## Export (measured adjustment)

```bash
ctrlnet adjust --project proj.sqlite --measured --format csv      --out points.csv
ctrlnet adjust --project proj.sqlite --measured --format obs-csv  --out observations.csv
ctrlnet adjust --project proj.sqlite --measured --format geojson  --out network.geojson
ctrlnet adjust --project proj.sqlite --measured --format dxf      --out network.dxf
```

* `csv`: `name, fixed, E, N, dE_mm, dN_mm, sigma_E_mm, sigma_N_mm` (a posteriori σ).
* `obs-csv`: `id, kind, label, value (m | deg), unit, sigma, residual (mm | ″), statistic,
  redundancy, status (ok | removed | flagged)`.
* `geojson`: station Points and observation LineStrings (angles as backsight–station–foresight)
  with residual/statistic/status properties. Coordinates are the project's planar E/N, **not WGS84**
  (RFC 7946 expects WGS84); the project CRS is written in a legacy `crs` member when set.
* `dxf`: AutoCAD R12 ASCII (AC1009); layers `CTRL_FIXED`, `CTRL_FREE`, `LABELS`, `OBS_DISTANCE`,
  `OBS_ANGLE`, `OBS_DIRECTION`, `OBS_AZIMUTH`, `OBS_REMOVED`; POINT + TEXT per station, LINE per
  observation leg. Non-ASCII names are written as `\U+XXXX`. Checked with ezdxf 1.x (audit: 0 errors).
