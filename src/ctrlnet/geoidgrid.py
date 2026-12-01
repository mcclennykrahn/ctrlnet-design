"""Geoid / height-anomaly grids: read GTX, ISG 2.0 (ASCII), ESRI ASCII grid and GeoTIFF; bilinear interpolation.

A :class:`GeoidGrid` is node-registered on geodetic latitude/longitude (degrees): node ``(i, j)`` lies at
``lat0 + i*dlat``, ``lon0 + j*dlon`` with row 0 the southern row. Values are metres (ISG "feet" files are
converted); missing nodes are NaN. :meth:`GeoidGrid.undulation` interpolates bilinearly in (lat, lon) —
the method of PROJ's vertical grids and of NGA INTPT with a 2x2 window — and raises
:class:`GeoidGridError` outside the grid or next to a missing node instead of extrapolating.

Formats (``read_geoid_grid(path, fmt="auto")``):

* ``gtx`` (NOAA VDatum / PROJ): big-endian header lat_ll, lon_ll, dlat, dlon (float64), nrows, ncols (int32),
  then float32 rows south→north, west→east; -88.8888 = no data.
* ``isg`` (International Service for the Geoid, format 2.0 and 1.0x): header between ``begin_of_head`` and
  ``end_of_head`` with lat/lon min/max, delta lat/lon (``deg`` or ``dms``), nrows, ncols, nodata, data units;
  rows north→south. Geodetic grids only.
* ``asc`` (ESRI ASCII grid): ncols, nrows, xllcorner|xllcenter, yllcorner|yllcenter, cellsize (or dx/dy),
  NODATA_value; rows north→south; x = longitude, y = latitude in degrees.
* ``tif`` (GeoTIFF, e.g. PROJ-data ``us_nga_egm96_15.tif``; needs rasterio): pixel centres are the nodes.

Projects store a cropped copy (:func:`grid_to_record` / :func:`grid_from_record`) so they stay self-contained.
"""
from __future__ import annotations

import base64
import hashlib
import re
import struct
import zlib
from dataclasses import dataclass, field
from math import floor, isfinite
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np

GTX_NODATA = -88.8888
MAX_STORED_NODES = 4_000_000


class GeoidGridError(ValueError):
    """Unreadable grid file, or a point outside the grid / next to missing data (user-facing, Chinese)."""


@dataclass
class GeoidGrid:
    lat0: float
    lon0: float
    dlat: float
    dlon: float
    values: np.ndarray  # (nlat, nlon), row 0 = southernmost
    name: str = ""
    source_format: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.values = np.asarray(self.values, dtype=float)
        if self.values.ndim != 2 or min(self.values.shape) < 2:
            raise GeoidGridError("格网至少需要 2×2 个节点")
        if not (self.dlat > 0 and self.dlon > 0):
            raise GeoidGridError("格网间距必须为正")

    @property
    def nlat(self) -> int:
        return int(self.values.shape[0])

    @property
    def nlon(self) -> int:
        return int(self.values.shape[1])

    @property
    def lat1(self) -> float:
        return self.lat0 + (self.nlat - 1) * self.dlat

    @property
    def lon1(self) -> float:
        return self.lon0 + (self.nlon - 1) * self.dlon

    @property
    def wraps(self) -> bool:
        """Global in longitude: the cell between the last and first column closes the circle."""
        return abs(self.nlon * self.dlon - 360.0) < 1e-6 * 360.0

    def _col(self, lon: float) -> float:
        for cand in (lon, lon - 360.0, lon + 360.0):
            c = (cand - self.lon0) / self.dlon
            if -1e-9 <= c <= self.nlon - 1 + 1e-9 or (self.wraps and -1e-9 <= c <= self.nlon + 1e-9):
                return c
        raise GeoidGridError(f"经度 {lon:.6f}° 不在格网范围 [{self.lon0:.6f}°, {self.lon1:.6f}°] 内")

    def _col_clamped(self, lon: float) -> float:
        """Column index of ``lon``, clamped to the grid edge when outside (for cropping)."""
        try:
            return self._col(lon)
        except GeoidGridError:
            last = self.nlon - 1
            cands = [(cand - self.lon0) / self.dlon for cand in (lon, lon - 360.0, lon + 360.0)]
            c = min(cands, key=lambda c: max(-c, c - last, 0.0))
            return min(max(c, 0.0), float(last))

    def undulation(self, lat: float, lon: float) -> float:
        """Bilinear geoid undulation / height anomaly (m) at geodetic ``lat``, ``lon`` (degrees)."""
        lat, lon = float(lat), float(lon)
        if not (isfinite(lat) and isfinite(lon)):
            raise GeoidGridError("经纬度必须为有限值")
        r = (lat - self.lat0) / self.dlat
        if not (-1e-9 <= r <= self.nlat - 1 + 1e-9):
            raise GeoidGridError(f"纬度 {lat:.6f}° 不在格网范围 [{self.lat0:.6f}°, {self.lat1:.6f}°] 内")
        c = self._col(lon)
        r0 = min(max(int(floor(r)), 0), self.nlat - 2)
        c0 = min(max(int(floor(c)), 0), self.nlon - 1 if self.wraps else self.nlon - 2)
        c1 = (c0 + 1) % self.nlon if self.wraps else c0 + 1
        fr, fc = r - r0, c - c0
        v = self.values
        q = (v[r0, c0], v[r0, c1], v[r0 + 1, c0], v[r0 + 1, c1])
        if not all(isfinite(x) for x in q):
            raise GeoidGridError(f"({lat:.6f}°, {lon:.6f}°) 邻近格网节点无数据")
        return float((q[0] * (1 - fc) + q[1] * fc) * (1 - fr) + (q[2] * (1 - fc) + q[3] * fc) * fr)

    def crop(self, lat_min: float, lat_max: float, lon_min: float, lon_max: float, margin_nodes: int = 2) -> "GeoidGrid":
        """Sub-grid covering the box plus ``margin_nodes`` nodes on each side, clipped to the grid (longitudes as
        in :meth:`_col`); callers check that their points are inside the result."""
        r0 = max(int(floor((lat_min - self.lat0) / self.dlat)) - margin_nodes, 0)
        r1 = min(int(floor((lat_max - self.lat0) / self.dlat)) + 1 + margin_nodes, self.nlat - 1)
        c_lo, c_hi = self._col_clamped(lon_min), self._col_clamped(lon_max)
        if c_hi < c_lo:  # box crosses the wrap seam
            c_hi += self.nlon
        c0 = int(floor(c_lo)) - margin_nodes
        c1 = int(floor(c_hi)) + 1 + margin_nodes
        if self.wraps:
            cols = [j % self.nlon for j in range(c0, c1 + 1)]
        else:
            c0, c1 = max(c0, 0), min(c1, self.nlon - 1)
            cols = list(range(c0, c1 + 1))
        if r1 - r0 < 1 or len(cols) < 2:
            raise GeoidGridError("裁剪范围与格网不重叠")
        return GeoidGrid(self.lat0 + r0 * self.dlat, self.lon0 + c0 * self.dlon, self.dlat, self.dlon,
                         self.values[r0:r1 + 1][:, cols], self.name, self.source_format, dict(self.meta))

    def describe(self) -> Dict[str, Any]:
        finite = self.values[np.isfinite(self.values)]
        return {"name": self.name, "format": self.source_format, "lat_min": self.lat0, "lat_max": self.lat1,
                "lon_min": self.lon0, "lon_max": self.lon1, "dlat_deg": self.dlat, "dlon_deg": self.dlon,
                "nrows": self.nlat, "ncols": self.nlon, "n_missing": int(self.values.size - finite.size),
                "min_m": float(finite.min()) if finite.size else None,
                "max_m": float(finite.max()) if finite.size else None, **self.meta}


# --- readers ---------------------------------------------------------------------------------------------
def _read_gtx(data: bytes) -> GeoidGrid:
    if len(data) < 40:
        raise GeoidGridError("GTX 文件过短")
    lat0, lon0, dlat, dlon, nrows, ncols = struct.unpack(">4d2i", data[:40])
    if not (0 < nrows < 100000 and 0 < ncols < 100000) or len(data) != 40 + 4 * nrows * ncols:
        raise GeoidGridError(f"GTX 头与文件长度不符（{nrows}×{ncols}，{len(data)} 字节）")
    vals = np.frombuffer(data, dtype=">f4", offset=40, count=nrows * ncols).astype(float).reshape(nrows, ncols)
    vals[np.abs(vals - GTX_NODATA) < 1e-3] = np.nan
    if lon0 >= 180.0:
        lon0 -= 360.0
    return GeoidGrid(lat0, lon0, dlat, dlon, vals, source_format="gtx")


_DMS = re.compile(r"^\s*(-?)\s*(\d+)\s*°\s*(\d+)\s*['’′]\s*(\d+(?:\.\d*)?)\s*(?:\"|”|″|'')?\s*$")


def _isg_number(text: str, dms: bool) -> float:
    text = text.strip()
    m = _DMS.match(text)
    if m:
        sign = -1.0 if m.group(1) else 1.0
        return sign * (int(m.group(2)) + int(m.group(3)) / 60.0 + float(m.group(4)) / 3600.0)
    if dms:
        raise GeoidGridError(f"ISG 度分秒格式无法解析：{text!r}")
    return float(text)


def _read_isg(text: str) -> GeoidGrid:
    if "begin_of_head" not in text or "end_of_head" not in text:
        raise GeoidGridError("ISG 文件缺少 begin_of_head / end_of_head")
    head = text.split("begin_of_head", 1)[1].split("end_of_head", 1)[0]
    body = text.split("end_of_head", 1)[1].split("\n", 1)[1] if "\n" in text.split("end_of_head", 1)[1] else ""
    h: Dict[str, str] = {}
    for line in head.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z _/]*?)\s*[:=]\s*(.*?)\s*$", line)
        if m:
            h[re.sub(r"\s+", " ", m.group(1).strip().lower())] = m.group(2)
    if h.get("data format", "grid").strip().lower() != "grid":
        raise GeoidGridError("仅支持 ISG 格网数据（data format = grid）")
    if h.get("coord type", "geodetic").strip().lower() not in ("geodetic", "---", ""):
        raise GeoidGridError("仅支持地理坐标 ISG 格网（coord type = geodetic）")
    dms = h.get("coord units", "deg").strip().lower() == "dms"
    nodata = float(h.get("nodata", "-9999"))
    if h.get("data ordering", "").replace(" ", "").lower().startswith("lat,lon"):
        return _read_isg_sparse(h, body, dms, nodata)
    try:
        lat_min, lat_max = _isg_number(h["lat min"], dms), _isg_number(h["lat max"], dms)
        lon_min, lon_max = _isg_number(h["lon min"], dms), _isg_number(h["lon max"], dms)
        dlat, dlon = _isg_number(h["delta lat"], dms), _isg_number(h["delta lon"], dms)
    except KeyError as exc:
        raise GeoidGridError(f"ISG 头缺少字段：{exc.args[0]}") from exc
    except ValueError as exc:
        raise GeoidGridError(f"ISG 头的范围/间距无法解析：{exc}") from exc
    try:
        vals = np.array([float(t) for t in body.split()], dtype=float)
    except ValueError as exc:
        raise GeoidGridError(f"ISG 数据区含非数值：{exc}") from exc
    nrows = int(float(h["nrows"])) if "nrows" in h else int(round((lat_max - lat_min) / dlat)) + 1
    ncols = int(float(h["ncols"])) if "ncols" in h else int(round((lon_max - lon_min) / dlon)) + 1
    if vals.size != nrows * ncols:
        raise GeoidGridError(f"ISG 数据个数 {vals.size} 与 nrows×ncols = {nrows}×{ncols} 不符")
    # node-registered (format 2.0: n = span/delta + 1) or cell-registered bounds (n = span/delta)
    if abs((lat_max - lat_min) / dlat + 1 - nrows) < 0.01 and abs((lon_max - lon_min) / dlon + 1 - ncols) < 0.01:
        lat0, lon0 = lat_min, lon_min
        dlat, dlon = (lat_max - lat_min) / (nrows - 1), (lon_max - lon_min) / (ncols - 1)  # undo rounded deltas
    elif abs((lat_max - lat_min) / dlat - nrows) < 0.01 and abs((lon_max - lon_min) / dlon - ncols) < 0.01:
        dlat, dlon = (lat_max - lat_min) / nrows, (lon_max - lon_min) / ncols
        lat0, lon0 = lat_min + dlat / 2, lon_min + dlon / 2
    else:
        raise GeoidGridError("ISG 头的范围、间距与 nrows/ncols 不一致")
    grid = vals.reshape(nrows, ncols)
    grid[np.abs(grid - nodata) < 1e-6 * max(1.0, abs(nodata))] = np.nan
    order = h.get("data ordering", "N-to-S").replace(" ", "").lower()
    if not order.startswith("s"):  # default N-to-S
        grid = grid[::-1]
    if h.get("data units", "meters").strip().lower().startswith("feet"):
        grid = grid * 0.3048
    meta = {k: h[k].strip() for k in ("model name", "data type", "ref ellipsoid", "ref frame", "tide system",
                                      "isg format") if k in h}
    if lon0 >= 180.0:
        lon0 -= 360.0
    return GeoidGrid(lat0, lon0, dlat, dlon, grid, name=meta.get("model name", ""), source_format="isg", meta=meta)


def _read_isg_sparse(h: Mapping[str, str], body: str, dms: bool, nodata: float) -> GeoidGrid:
    """ISG 'lat, lon, N' point listing: accepted when the points lie on a regular lattice (missing nodes = NaN)."""
    try:
        rows = [[_isg_number(t, dms) if j < 2 else float(t) for j, t in enumerate(line.split())]
                for line in body.splitlines() if line.strip()]
    except ValueError as exc:
        raise GeoidGridError(f"ISG 散点数据无法解析：{exc}") from exc
    if not rows or any(len(r) != 3 for r in rows):
        raise GeoidGridError("ISG 散点数据每行应为 lat lon N 三列")
    arr = np.array(rows, dtype=float)
    lats, lons = np.unique(arr[:, 0].round(7)), np.unique(arr[:, 1].round(7))
    if lats.size < 2 or lons.size < 2:
        raise GeoidGridError("ISG 散点数据至少需要 2×2 个格网节点")
    dlat, dlon = (lats[-1] - lats[0]) / (lats.size - 1), (lons[-1] - lons[0]) / (lons.size - 1)
    if np.abs(np.diff(lats) - dlat).max() > 1e-6 or np.abs(np.diff(lons) - dlon).max() > 1e-6:
        raise GeoidGridError("ISG 散点不在规则格网上，无法作为格网模型使用")
    grid = np.full((lats.size, lons.size), np.nan)
    i = np.rint((arr[:, 0] - lats[0]) / dlat).astype(int)
    j = np.rint((arr[:, 1] - lons[0]) / dlon).astype(int)
    v = arr[:, 2].copy()
    v[np.abs(v - nodata) < 1e-6 * max(1.0, abs(nodata))] = np.nan
    grid[i, j] = v
    if h.get("data units", "meters").strip().lower().startswith("feet"):
        grid = grid * 0.3048
    meta = {k: h[k].strip() for k in ("model name", "data type", "ref ellipsoid", "ref frame", "tide system",
                                      "isg format") if k in h}
    lon0 = float(lons[0]) - 360.0 if lons[0] >= 180.0 else float(lons[0])
    return GeoidGrid(float(lats[0]), lon0, float(dlat), float(dlon), grid, name=meta.get("model name", ""),
                     source_format="isg", meta=meta)


def _read_asc(text: str) -> GeoidGrid:
    lines = text.splitlines()
    h: Dict[str, float] = {}
    i = 0
    while i < len(lines):
        parts = lines[i].split()
        if len(parts) == 2 and re.match(r"^[A-Za-z_]+$", parts[0]):
            h[parts[0].lower()] = float(parts[1])
            i += 1
        else:
            break
    try:
        ncols, nrows = int(h["ncols"]), int(h["nrows"])
    except KeyError as exc:
        raise GeoidGridError("ESRI ASCII 格网缺少 ncols / nrows") from exc
    dx = h.get("dx", h.get("cellsize"))
    dy = h.get("dy", h.get("cellsize"))
    if dx is None or dy is None:
        raise GeoidGridError("ESRI ASCII 格网缺少 cellsize（或 dx/dy）")
    if "xllcenter" in h:
        lon0, lat0 = h["xllcenter"], h["yllcenter"]
    elif "xllcorner" in h:
        lon0, lat0 = h["xllcorner"] + dx / 2, h["yllcorner"] + dy / 2
    else:
        raise GeoidGridError("ESRI ASCII 格网缺少 xllcorner/xllcenter")
    try:
        vals = np.array([float(t) for t in " ".join(lines[i:]).split()], dtype=float)
    except ValueError as exc:
        raise GeoidGridError(f"ESRI ASCII 数据区含非数值：{exc}") from exc
    if vals.size != nrows * ncols:
        raise GeoidGridError(f"ESRI ASCII 数据个数 {vals.size} 与 {nrows}×{ncols} 不符")
    grid = vals.reshape(nrows, ncols)[::-1]
    if "nodata_value" in h:
        grid[grid == h["nodata_value"]] = np.nan
    if not (-90.0 <= lat0 <= 90.0 and -360.0 <= lon0 <= 360.0):
        raise GeoidGridError("ESRI ASCII 格网必须是经纬度（度）坐标")
    return GeoidGrid(lat0, lon0 - 360.0 if lon0 >= 180.0 else lon0, dy, dx, grid, source_format="asc")


def _read_tif(path: Path) -> GeoidGrid:
    try:
        import rasterio
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise GeoidGridError("读取 GeoTIFF 格网需要 rasterio（pip install -e \".[terrain]\"）") from exc
    with rasterio.open(path) as ds:
        a, b, c, d, e, f = tuple(ds.transform)[:6]
        if abs(b) > 1e-12 or abs(d) > 1e-12:
            raise GeoidGridError("GeoTIFF 格网不能有旋转")
        vals = ds.read(1).astype(float)
        if ds.nodata is not None and isfinite(ds.nodata):
            vals[vals == ds.nodata] = np.nan
    # pixel centres are the nodes
    dlon, dlat = a, -e
    lon0 = c + a / 2
    lat_top = f + e / 2
    grid = vals[::-1] if dlat > 0 else vals
    dlat = abs(dlat)
    lat0 = lat_top - (vals.shape[0] - 1) * dlat if e < 0 else lat_top
    return GeoidGrid(lat0, lon0 - 360.0 if lon0 >= 180.0 else lon0, dlat, dlon, grid, source_format="tif")


FORMATS = ("gtx", "isg", "asc", "tif")


def read_geoid_grid(path: Path | str, fmt: str = "auto") -> GeoidGrid:
    path = Path(path)
    if not path.is_file():
        raise GeoidGridError(f"格网文件不存在：{path}")
    if fmt == "auto":
        ext = path.suffix.lower().lstrip(".")
        fmt = {"gtx": "gtx", "isg": "isg", "asc": "asc", "tif": "tif", "tiff": "tif"}.get(ext, "")
        if not fmt:
            head = path.read_bytes()[:4096]
            fmt = "isg" if b"begin_of_head" in head else ("asc" if head.lower().startswith(b"ncols") else "")
        if not fmt:
            raise GeoidGridError(f"无法识别格网格式（扩展名 {path.suffix!r}）；请用 --format {'/'.join(FORMATS)}")
    if fmt not in FORMATS:
        raise GeoidGridError(f"格网格式只能是 {'/'.join(FORMATS)}")
    raw = path.read_bytes()
    if fmt == "gtx":
        grid = _read_gtx(raw)
    elif fmt == "tif":
        grid = _read_tif(path)
    else:
        text = raw.decode("utf-8", errors="replace")
        grid = _read_isg(text) if fmt == "isg" else _read_asc(text)
    grid.name = grid.name or path.stem
    grid.meta.update(source_file=path.name, source_sha256=hashlib.sha256(raw).hexdigest())
    return grid


# --- writers (exchange, fixtures) ------------------------------------------------------------------------
def write_gtx(grid: GeoidGrid, path: Path | str) -> None:
    vals = np.where(np.isfinite(grid.values), grid.values, GTX_NODATA).astype(">f4")
    Path(path).write_bytes(struct.pack(">4d2i", grid.lat0, grid.lon0, grid.dlat, grid.dlon, grid.nlat, grid.nlon)
                           + vals.tobytes())


def write_isg(grid: GeoidGrid, path: Path | str, nodata: float = -9999.0) -> None:
    head = ["begin_of_head ================================================",
            f"model name     : {grid.name or 'grid'}", "data type      : geoid", "data units     : meters",
            "data format    : grid", "data ordering  : N-to-S, W-to-E", "coord type     : geodetic",
            "coord units    : deg",
            f"lat min        = {grid.lat0:12.6f}", f"lat max        = {grid.lat1:12.6f}",
            f"lon min        = {grid.lon0:12.6f}", f"lon max        = {grid.lon1:12.6f}",
            f"delta lat      = {grid.dlat:12.6f}", f"delta lon      = {grid.dlon:12.6f}",
            f"nrows          = {grid.nlat:12d}", f"ncols          = {grid.nlon:12d}", f"nodata         = {nodata:12.4f}",
            "ISG format     =          2.0", "end_of_head =================================================="]
    rows = [" ".join(f"{(v if isfinite(v) else nodata):10.4f}" for v in row) for row in grid.values[::-1]]
    Path(path).write_text("\n".join(head + rows) + "\n", encoding="utf-8")


def write_asc(grid: GeoidGrid, path: Path | str, nodata: float = -9999.0) -> None:
    if abs(grid.dlat - grid.dlon) > 1e-12:
        head = [f"ncols {grid.nlon}", f"nrows {grid.nlat}", f"xllcenter {grid.lon0!r}", f"yllcenter {grid.lat0!r}",
                f"dx {grid.dlon!r}", f"dy {grid.dlat!r}"]
    else:
        head = [f"ncols {grid.nlon}", f"nrows {grid.nlat}", f"xllcenter {grid.lon0!r}", f"yllcenter {grid.lat0!r}",
                f"cellsize {grid.dlat!r}"]
    head.append(f"NODATA_value {nodata}")
    rows = [" ".join(repr(float(v)) if isfinite(v) else str(nodata) for v in row) for row in grid.values[::-1]]
    Path(path).write_text("\n".join(head + rows) + "\n", encoding="utf-8")


# --- project storage -------------------------------------------------------------------------------------
def grid_to_record(grid: GeoidGrid) -> Dict[str, Any]:
    """JSON-safe record (float64 values, zlib + base64) stored in project metadata ``geoid``."""
    if grid.values.size > MAX_STORED_NODES:
        raise GeoidGridError(f"格网节点数 {grid.values.size} 过多，请裁剪到工程范围后再导入")
    blob = base64.b64encode(zlib.compress(np.ascontiguousarray(grid.values, dtype="<f8").tobytes(), 6)).decode("ascii")
    return {"schema": 1, "name": grid.name, "format": grid.source_format, "lat0": grid.lat0, "lon0": grid.lon0,
            "dlat": grid.dlat, "dlon": grid.dlon, "nrows": grid.nlat, "ncols": grid.nlon, "values_zlib_b64": blob,
            "meta": {k: v for k, v in grid.meta.items() if isinstance(v, (str, int, float, bool))}}


def grid_from_record(rec: Mapping[str, Any]) -> GeoidGrid:
    raw = zlib.decompress(base64.b64decode(rec["values_zlib_b64"]))
    vals = np.frombuffer(raw, dtype="<f8").reshape(int(rec["nrows"]), int(rec["ncols"])).copy()
    return GeoidGrid(float(rec["lat0"]), float(rec["lon0"]), float(rec["dlat"]), float(rec["dlon"]), vals,
                     name=str(rec.get("name") or ""), source_format=str(rec.get("format") or ""),
                     meta=dict(rec.get("meta") or {}))


# --- project integration ---------------------------------------------------------------------------------
def project_point_latlon(project: Mapping[str, Any]) -> List[Tuple[str, float, float]]:
    from .tmcrs import tm_inverse, tm_params

    tm = tm_params(project.get("crs"))
    out: List[Tuple[str, float, float]] = []
    for p in project.get("points") or []:
        # same lat/lon as the hybrid model uses (TM inverse of E/N); stored lat/lon only without a TM CRS
        if tm is not None and p.get("E") is not None and p.get("N") is not None:
            out.append((str(p.get("name")),) + tuple(tm_inverse(float(p["E"]), float(p["N"]), tm)))
        elif p.get("lat") is not None and p.get("lon") is not None:
            out.append((str(p.get("name")), float(p["lat"]), float(p["lon"])))
    return out


def import_project_geoid(project_path: Path | str, grid_path: Path | str, *, fmt: str = "auto",
                         margin_deg: float = 0.1, project_id: Optional[str] = None) -> Dict[str, Any]:
    """Read a grid file, crop it to the project's point extent (+ ``margin_deg``) and store it in the
    project metadata ``geoid``; returns the stored grid's description. Every project point must be
    interpolable (inside the grid, no nodata neighbours)."""
    from .store import load_project, update_project_metadata

    grid = read_geoid_grid(grid_path, fmt)
    project = load_project(project_path, project_id)
    ll = project_point_latlon(project)
    if not ll:
        raise GeoidGridError("工程点没有经纬度，且 CRS 不是横轴墨卡托投影，无法确定格网裁剪范围")
    lats, lons = [a for _, a, _ in ll], [b for _, _, b in ll]
    m = max(float(margin_deg), 0.0)
    crop = grid.crop(min(lats) - m, max(lats) + m, min(lons) - m, max(lons) + m)
    bad = []
    for name, la, lo in ll:
        try:
            crop.undulation(la, lo)
        except GeoidGridError:
            bad.append(name)
    if bad:
        raise GeoidGridError("以下工程点不在格网有效范围内：" + ", ".join(bad[:20]))
    record = grid_to_record(crop)
    record["imported_from"] = {"file": Path(grid_path).name, "margin_deg": m,
                               "full_grid": {k: v for k, v in grid.describe().items()
                                             if k in ("nrows", "ncols", "lat_min", "lat_max", "lon_min", "lon_max")}}
    update_project_metadata(project_path, {"geoid": record}, project_id=project_id)
    return crop.describe()


def project_geoid(project_path: Path | str, project_id: Optional[str] = None) -> Optional[GeoidGrid]:
    from .store import load_project

    rec = (load_project(project_path, project_id).get("metadata") or {}).get("geoid")
    return grid_from_record(rec) if rec else None


def clear_project_geoid(project_path: Path | str, project_id: Optional[str] = None) -> None:
    from .store import update_project_metadata

    update_project_metadata(project_path, {"geoid": None}, project_id=project_id)


def geoid_from_payload(payload: Mapping[str, Any]) -> Optional[GeoidGrid]:
    rec = payload.get("geoid")
    return grid_from_record(rec) if rec else None


__all__ = ["GeoidGrid", "GeoidGridError", "read_geoid_grid", "write_gtx", "write_isg", "write_asc",
           "grid_to_record", "grid_from_record", "FORMATS", "import_project_geoid", "project_geoid",
           "clear_project_geoid", "geoid_from_payload", "project_point_latlon"]
