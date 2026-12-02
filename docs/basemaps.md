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
The CTRLNET server never fetches, proxies or caches remote tiles; requests go directly from
the browser to the provider and only after the user picks an online source.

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
nodata transparency in PNG. It reads local files only. Zooms are explicit (0–30);
the default 4096-tile ceiling rejects oversized requests before writing. Crop the
source or narrow zooms for larger surveys. The output must not already exist;
failed imports leave no partial cache. No source imagery is changed.

Palette imports use nearest-neighbour resampling to preserve table colours; nodata and masks control transparency (GeoTIFF colour-table alpha is not supported).

This importer does not scale 16-bit data or
support polar / dateline-crossing coverage. It does not infer rights from the file;
provide the source and applicable licence yourself. Empty/transparent tiles are
omitted, so the existing coverage/failure status can report missing tiles honestly.
