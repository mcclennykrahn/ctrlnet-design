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

**Per-project memory.** The chosen basemap and overlay settings are stored in the
browser (`localStorage`, key `ctrlnet:basemap:project:<project id>` on the dashboard and
`ctrlnet:basemap:editor:thesis` in the editor). Nothing is written to the project database.
A fallback caused by a failure never overwrites the saved choice.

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
