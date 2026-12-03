# Basemaps: real imagery, road map and DEM

Every map view (dashboard `/` and `/dashboard`, editor `/thesis`) can switch between:

| Source | Network | Notes |
| --- | --- | --- |
| Offline DEM (default) | none | Copernicus GLO-30 hillshade / hypsometric tint, project CRS (CRS.Simple on the dashboard). |
| Offline DEM, EPSG:3857 (dashboard) | none | Same DEM re-projected to Web Mercator, shown with the WGS84 overlays. |
| Local MBTiles | none | Any `*.mbtiles` placed next to the project database (or `tiles_dir`). |
| **Real imagery · Esri World Imagery** | online | Satellite/aerial imagery. |
| Road map · OpenStreetMap | online | Standard OSM tiles. |
| User XYZ sources | online | Optional, see below (e.g. Tianditu with a personal key). |

The dashboard has quick buttons **DEM 地形 / 实景影像 / 道路地图** plus the full list.
On imagery or road tiles the DEM hillshade can be drawn on top as a translucent overlay
(dashboard: opacity slider, default 35 %, toggle via *图层 → DEM 晕渲*; editor: *叠加 DEM 晕渲*).

**Stored in the project file.** The chosen basemap and overlay settings are saved with the
project, so they travel with the file (and with project packages):

* Dashboard: `projects.metadata_json → basemap = {basemap, demOpacity}` in the SQLite project,
  written by `PUT /api/project/basemap` and returned as `basemap_preference` by `GET /api/project`.
* Editor: `basemap_preference = {basemap, demOverlay, demOpacity}` in the editor draft, named
  saved projects and the exported JSON (`PUT /api/thesis/basemap`). Changing it is not an undoable
  edit, and undo/redo keep the current choice; an invalid value in an imported JSON is dropped
  without blocking the import.
* Ids are validated (`offline`, `warped-dem`, `mbtiles:<name>`, or a catalogue id; opacity 0–100);
  the value does not enter snapshot hashes, so cached results stay valid.
* The browser keeps a copy in `localStorage` (`ctrlnet:basemap:project:<project id>`,
  `ctrlnet:basemap:editor:thesis`) used when the file has no choice yet or the write fails;
  the file wins when both exist. A fallback caused by a tile failure never overwrites the choice.

**Honest status and offline fallback.** The status line counts the tiles that actually
arrived in the current view. If every tile request fails, or no tile arrives within
12 s, the view falls back to a local MBTiles source that covers the area, otherwise to the
offline DEM, and the status says so ("…瓦片未加载（…），已回退…"). Partial failures are
reported as such and never as "loaded".

**Licences / attribution.** Attribution is always shown in the map corner and a licence
note with a link to the terms is shown under the selector.
- Esri World Imagery: "Powered by Esri · Source: Esri, Vantor, Earthstar Geographics, and
  the GIS User Community" (the service's own `copyrightText`). Use is governed by the Esri
  terms of use; production/commercial deployments need their own ArcGIS licence. Tiles
  must not be bulk-downloaded or cached offline.
- OpenStreetMap: © OpenStreetMap contributors (ODbL); the public tile server may only be
  used interactively under the OSMF tile usage policy, no bulk scraping.
For these two built-in services the CTRLNET server never fetches, proxies or caches tiles;
requests go directly from the browser to the provider and only after the user picks them.
(Project sources, below, are the opposite: they go through the local server on purpose.)
A report basemap with `satellite` / `road` fetches at most 12 tiles for one figure, never
caches or exports them, and prints the attribution on the figure and in the text.

## Inventory of what existed before project sources

| Source | Where | Server fetches? | Cache / export | Attribution |
| --- | --- | --- | --- | --- |
| Esri World Imagery | `basemaps.BUILTIN_SOURCES` → browser | no | none (terms forbid) | shown + licence note |
| OSM standard | same | no | none (OSMF policy) | shown + licence note |
| `CTRLNET_BASEMAP_SOURCES` XYZ | env JSON file, browser-direct | no | none | mandatory, escaped |
| Offline DEM / DEM EPSG:3857 | project DEM, server renders | local only | warp cache | project DEM text |
| Local MBTiles | `*.mbtiles` beside the project, `/tiles/…` | local only | the file itself | from metadata |
| Orthophoto import | `ctrlnet tiles import-orthophoto` | local file only | writes MBTiles | `--attribution` |

Gaps that motivated project sources: no WMTS; no way to keep a source inside the project;
keys could only sit in a tile URL visible to the browser; no failure reasons (a bare "tile
error"); no basemap in reports; no way to make a small licensed offline copy.

## Project imagery sources: user XYZ and WMTS

A project can carry up to 20 imagery sources of its own (`projects.metadata.tile_sources` in
the SQLite project; `tile_sources` in the editor draft, named projects and exported JSON).
They appear in the basemap selector under *项目影像来源*, work on the dashboard, the neutral
editor (`/editor`), in reports and from the CLI. Thesis mode (`/thesis`) is unchanged.

Tiles of a project source are fetched by the **local server** (`/api/project/basemap/tile/{id}/{z}/{x}/{y}`,
editor: `/api/editor/basemap/tile/…`) and always delivered as 256 px Web-Mercator tiles. That keeps
the key out of the browser and lets the server do what a Leaflet template cannot.

**Types.**
* `xyz`: a template with `{z}` `{x}` `{y}` (or `{-y}` for TMS; `{s}` + `subdomains`), 256 or 512 px
  (512 px tiles are cut into 256 px quarters), `zoom_offset`, optional `tiling: geographic`
  for a 2:1 longitude/latitude pyramid (CGCS2000 / WGS84, the Tianditu *c* style).
* `wmts`: made from a GetCapabilities document: **KVP and RESTful** (`ResourceURL`) GetTile,
  layer, style, format, TileMatrixSet and the dimension defaults are taken from the document.

**Coordinate systems.**
* EPSG:3857 pyramids (the Tianditu *w* style, Google/OSM/ESRI schemes): used directly.
* Geographic pyramids EPSG:4326, CRS:84 and **EPSG:4490 (CGCS2000)** (the Tianditu *c* style):
  the server resamples (bilinear) up to 16 source tiles into each 256 px Mercator tile. CGCS2000 and
  WGS84 are treated as identical (they differ by centimetres, far below a pixel); 4326 lat/lon axis
  order is detected from the matrix corner.
* **Not supported, said so in the UI/CLI:** projected matrix sets (Gauss-Krüger, UTM, any other
  EPSG): they cannot be laid over a Web-Mercator map without reprojecting every tile.
  They are listed with the reason and cannot be chosen. Tested against local mock servers that follow the
  Tianditu *c*/*w* matrix-set layout; the real Tianditu service was **not** contacted (it needs a personal
  key and its terms apply).

**Keys.** A source stores only the *name* of the key parameter and optionally an environment variable name
(`key: {param, env}`), never a value. The value comes from that environment variable or from the server's
memory (`PUT …/sources/{id}/key`, or the key field of the panel; lost at restart). A key pasted inside a
URL is detected, replaced by `{key}` and kept in memory only. Error messages, logs, probe results, reports,
exports, MBTiles metadata, the project file and the editor JSON are redacted/free of it. The CLI reads the key
from the environment only (never from an argument).

**Failures are attributed** (`X-Ctrlnet-Failure` header, `probe`, the dashboard status line):
`invalid_config`, `key_missing`, `blocked`, `dns`, `connect`, `timeout`, `tls`, `auth`, `not_found`,
`rate_limited`, `server_error`, `http_error`, `bad_content` (e.g. an OGC ExceptionReport or a login page
returned with status 200), `too_large`, `out_of_range`, `unsupported`, `not_allowed`. Per-source timeout 1–60 s
(default 10), redirects ≤ 3, tile ≤ 6 MB, capabilities ≤ 8 MB, XML with DOCTYPE/ENTITY refused.

**Network safety.** Loopback/private addresses are refused unless the source sets `allow_private_network`
(for your own tile server); link-local/metadata, multicast and reserved addresses are always refused, and
redirects are checked hop by hop. `198.18.0.0/15` (benchmarking range used by transparent-proxy / "fake-IP" DNS)
is treated as public. Hosts are resolved before connecting, so DNS rebinding between the check and the
connection is not excluded; do not expose this API beyond localhost.

**Attribution** is mandatory (`attribution`), shown in the map corner (escaped plain text), printed on the
report figure and in the report text, and written to exported MBTiles metadata.

**Cache and offline copies follow the source's terms.** Both are off by default and only enabled by the
source's own `allow_cache` / `allow_offline_export` flags, which you set after reading its terms.
* `allow_cache`: SQLite tile cache (TTL `max_age_s`, 256 MB cap) under `~/.cache/ctrlnet/tiles`
  (`CTRLNET_TILE_CACHE`); a 60 s in-memory copy always exists so the four quarters of a 512 px tile or a
  resampled tile share one request. `DELETE …/cache` or `ctrlnet basemap cache … clear` empties it.
* Offline MBTiles: `ctrlnet basemap export-mbtiles` / the dashboard panel / `POST …/export` write a
  256 px MBTiles of the current view and chosen zooms **after** the source allows it. Hard limits: 10 000
  tiles (default 500), 0.15 s between tiles, abort on auth/key/rate-limit/5 consecutive failures, file
  removed on failure. Never allowed for the built-in Esri/OSM services. Metadata carries the attribution and
  terms URL, not the upstream URL or any key. This is a small licensed copy, not a way to mirror a service.

**CLI.**

```sh
ctrlnet basemap caps --url 'https://host/wmts' --key-param tk --key-env TDT_KEY        # layers, styles, matrix sets, verdicts
ctrlnet basemap add-wmts --project p.sqlite --url 'https://host/wmts' --layer img --id tdt-img \
    --label '天地图影像' --attribution '© 天地图' --key-param tk --key-env TDT_KEY
ctrlnet basemap add-xyz --project p.sqlite --id ortho --label '正射' --attribution '© 提供方' \
    --url 'https://tiles.example/{z}/{x}/{y}.png' --max-zoom 19
ctrlnet basemap list|probe|remove --project p.sqlite [ID]
ctrlnet basemap export-mbtiles --project p.sqlite ID --bounds W S E N --zooms 15,16 --out area.mbtiles
ctrlnet report --project p.sqlite --basemap ID        # also: GET /api/report?basemap=ID
```

**API** (dashboard prefix `/api/project/basemap`, editor `/api/editor/basemap`): `GET|POST /sources`,
`DELETE /sources/{id}`, `PUT /sources/{id}/key`, `POST /wmts/capabilities`, `POST /wmts/source`,
`GET /tile/{id}/{z}/{x}/{y}`, `POST /sources/{id}/probe`, `POST /sources/{id}/export` (dashboard only),
`GET|DELETE /cache`. `GET /api/basemaps` is unchanged.

**Report basemap.** `ctrlnet report --basemap ID` (or `?basemap=ID`) adds `design_basemap.png`: the project points
on at most 12 tiles at the highest zoom that fits, with the attribution on the figure and a *底图来源与署名*
paragraph in §11; §13's reproduction command includes `--basemap ID`. A source without `allow_report`, a
missing key or failing tiles produce a note in the report instead of aborting it. Reports with a basemap are not
cached by the dashboard. Points need a TM CRS or lon/lat to be placed.

**Known limits.** Projected matrix sets and WMS are unsupported; WMTS time/elevation dimensions use the
document defaults; no tile-level rate limiting beyond export pacing; a key held in memory is lost at restart;
the browser tile layer needs the server running (no direct mode for project sources).

## Extra XYZ sources (`CTRLNET_BASEMAP_SOURCES`)

Point `CTRLNET_BASEMAP_SOURCES` at a JSON file **outside the repository** (keys must
never be committed):

```json
{"sources": [
  {"id": "tdt-img", "kind": "imagery", "label": "天地图影像", "short_label": "天地图",
   "url": "https://t{s}.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=YOUR_KEY",
   "subdomains": "01234567", "maxNativeZoom": 18,
   "attribution": "© 国家地理信息公共服务平台 天地图", "terms_url": "https://www.tianditu.gov.cn/"}
]}
```

Rules: `https://` only, `{z}`, `{x}`, `{y}` required (`{s}` allowed in the host), lowercase
id not clashing with built-ins, attribution mandatory (rendered as escaped plain text),
at most 20 entries; invalid entries are skipped. Note that a key placed in a tile URL is
visible to the browser, as with any client-side tile service.

## Local PNG/JPEG imagery caches

Use a legally obtained raster MBTiles archive next to the project database (or in
`tiles_dir`), with a filename containing only letters, digits, `_` or `-`.
Select **离线 MBTiles · name** on either map. PNG and JPEG payloads are supported;
the server detects the image format even when external metadata is stale. The
compatible `/tiles/name/z/x/y.png` URL returns `image/jpeg` for JPEG bytes. Unsupported
or corrupt payloads return HTTP 422 and enter the existing tile-failure handling.
External 512px raster tiles remain supported. The Python cache writer accepts
256px PNG/JPEG and prevents mixing formats within a cache.

`ctrlnet tiles imagery.mbtiles --out xyz` exports original bytes with `.png` or `.jpg`
extensions according to the payload. This never downloads public-service imagery.


## Import a local orthophoto GeoTIFF

Install `ctrlnet[tiles]`, then convert imagery you are permitted to cache:

```sh
ctrlnet tiles import-orthophoto survey.tif survey.mbtiles --min-zoom 12 --max-zoom 18 --max-tiles 4096 --attribution "Survey provider · licensed for this project"
```

Put the output beside the project database (or in `tiles_dir`) and reload the maps.
Select **离线 MBTiles · survey** on dashboard or editor. Source/licence text appears
in the map attribution and below the selector, escaped as plain text.

The importer accepts georeferenced uint8 RGB/RGBA or grayscale (with optional alpha), or single-band palette GeoTIFFs in a GDAL-supported CRS,
warps each 256px tile to Web Mercator (bilinear for RGB/grayscale), and retains alpha /
nodata transparency in PNG. It reads local files only. Zooms can be explicit (0–30);
the default 4096-tile ceiling rejects oversized requests before writing. Crop the
source or narrow zooms for larger surveys. The output must not already exist;
failed imports leave no partial cache. No source imagery is changed.

Alternatively, replace both zoom flags with `--auto-zoom` to build a pyramid from
zoom 0 up to the level estimated from GDAL's suggested Web Mercator pixel size.
The upper level targets that display resolution or finer, within zoom 0–30.
Overview tiles are written where the source has visible pixels. Zoom in before
selecting a small orthophoto if it falls below display resolution in the current
view. The selector and cache metadata show the saved zoom bounds. The tile
ceiling covers the entire planned pyramid, including tiles checked for visible
pixels. Crop the source or choose explicit zooms if the import exceeds the
ceiling. Metadata also records the selection method and projected source pixel
size in metres.

Palette imports use nearest-neighbour resampling to preserve table colours; nodata and masks control transparency (GeoTIFF colour-table alpha is not supported).

Uint16 grayscale/RGB GeoTIFFs (including gray+alpha/RGBA) require an explicit
`--display-range LOW HIGH` with `0 <= LOW < HIGH <= 65535`. Colour samples are
linearly scaled to 0–255, clipped and rounded; source data is unchanged. For example:

```bash
ctrlnet tiles import-orthophoto survey16.tif survey.mbtiles \
  --min-zoom 12 --max-zoom 16 --display-range 1000 5000 \
  --attribution "Survey provider; permitted local use"
```

Uint16 alpha always uses the full 0–65535 range (0 transparent, 65535 opaque),
independent of display contrast; uint8 alpha uses 0–255. For either bit depth,
alpha combined with nodata or an independent mask is rejected: merge those coverage definitions into alpha before import. Uint16 palette,
signed/float samples and automatic contrast are unsupported.

The importer does not support polar / dateline-crossing coverage. It does not infer rights from the file;
provide the source and applicable licence yourself. Empty/transparent tiles are
omitted, so the existing coverage/failure status can report missing tiles honestly.

For an explicitly reduced-resolution preview cache, add `--fit-tile-budget` to
`--auto-zoom`. This selects the highest complete pyramid that fits `--max-tiles`
(including coverage checks), without exceeding the native target. The default
still rejects oversized pyramids. JSON output reports `native_zoom`,
`selected_zoom`, `resolution_reduced` and the actual saved `minzoom`/`maxzoom`;
cache metadata retains the target, selected level and budget. Very small footprints
can still fail if the reduced pyramid contains no visible pixels. Manual zoom
requests cannot use this option. Source files are unchanged.
