"""Horizontal grid-shift transformations: NTv2 (``.gsb``) and PROJ GeoTIFF ``HORIZONTAL_OFFSET`` grids.

The arithmetic follows PROJ 9.8 ``hgridshift`` (``src/grids.cpp``) so results can be compared with PROJ:

* grids work in radians; NTv2 longitudes are positive west and are negated; every node shift is converted to
  radians and rounded to ``float32`` (as PROJ does);
* the grid used for a point is the first top-level grid whose extent contains it (tolerance 1e-5 of the
  resolution), then recursively the first child (sub-grid) that contains it;
* bilinear interpolation, with nodes on the last row / column snapped as in ``pj_hgrid_interpolate``;
* inverse: fixed-point iteration (at most 10 iterations, tolerance 1e-12 rad). When an iterate leaves the
  current grid, iteration moves to the grid found at that iterate.

NTv2 files are read by this module directly. GeoTIFF grids are read with rasterio (optional dependency), following
the PROJ GeoTIFF grid (GTG) rules: band descriptions, ``positive_value``, ``UNITTYPE`` (arc-second / degree /
radian), extra IFDs as sub-grids nested by ``grid_name`` / ``parent_grid_name`` or by extent.
"""
from __future__ import annotations

import base64
import hashlib
import math
import struct
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

REL_TOLERANCE = 1e-5          # REL_TOLERANCE_HGRIDSHIFT
MAX_ITERATIONS = 10
TOL = 1e-12
DEG = math.pi / 180.0
ARC_SECOND = DEG / 3600.0
MAX_STORED_NODES = 2_000_000
FORMATS = ("ntv2", "gtiff")


class GridShiftError(ValueError):
    """Unreadable grid, point outside the grid, or an unusable project."""


@dataclass(eq=False)
class SubGrid:
    """One (sub-)grid. Extent and resolution in radians. Arrays are (rows, cols), row 0 south, column 0 west; shifts in
    radians as float32, longitude positive east."""
    name: str
    west: float
    east: float
    south: float
    north: float
    res_x: float
    res_y: float
    lat_shift: np.ndarray
    lon_shift: np.ndarray
    parent: str = ""
    children: List["SubGrid"] = field(default_factory=list)

    @property
    def width(self) -> int:
        return int(self.lon_shift.shape[1])

    @property
    def height(self) -> int:
        return int(self.lon_shift.shape[0])

    def full_world(self) -> bool:
        return self.east - self.west + self.res_x >= 2 * math.pi - 1e-10

    def contains(self, o: "SubGrid") -> bool:
        return o.west >= self.west and o.east <= self.east and o.south >= self.south and o.north <= self.north

    def epsilon(self) -> float:
        return (self.res_x + self.res_y) * REL_TOLERANCE

    def grid_at(self, lam: float, phi: float) -> "SubGrid":
        for child in self.children:
            if _in_extent(lam, phi, child, child.epsilon()):
                return child.grid_at(lam, phi)
        return self

    def insert(self, sub: "SubGrid") -> None:
        for cand in self.children:
            if cand.contains(sub):
                cand.insert(sub)
                return
        self.children.append(sub)

    def walk(self, depth: int = 0):
        yield self, depth
        for c in self.children:
            yield from c.walk(depth + 1)

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "parent": self.parent or None, "rows": self.height, "cols": self.width,
                "lat_min": self.south / DEG, "lat_max": self.north / DEG, "lon_min": self.west / DEG,
                "lon_max": self.east / DEG, "dlat_arcsec": self.res_y / ARC_SECOND, "dlon_arcsec": self.res_x / ARC_SECOND}


def _in_extent(lam: float, phi: float, g: SubGrid, eps: float = 0.0) -> bool:
    if not (phi + eps >= g.south and phi - eps <= g.north):
        return False
    if g.full_world():
        return True
    if lam + eps < g.west:
        lam += 2 * math.pi
    elif lam - eps > g.east:
        lam -= 2 * math.pi
    return lam + eps >= g.west and lam - eps <= g.east


def _interpolate(t_lam: float, t_phi: float, g: SubGrid) -> Optional[Tuple[float, float]]:
    """pj_hgrid_interpolate: (t_lam, t_phi) relative to the grid's south-west node; shift (dlam, dphi) or None."""
    t_lam /= g.res_x
    t_phi /= g.res_y
    ix = 0 if math.isnan(t_lam) else int(math.floor(t_lam))
    iy = 0 if math.isnan(t_phi) else int(math.floor(t_phi))
    fx, fy = t_lam - ix, t_phi - iy
    if ix < 0:
        if ix == -1 and fx > 1 - 10 * REL_TOLERANCE:
            ix, fx = 0, 0.0
        else:
            return None
    elif ix + 1 >= g.width:
        if ix + 1 == g.width and fx < 10 * REL_TOLERANCE:
            ix, fx = ix - 1, 1.0
        else:
            return None
    if iy < 0:
        if iy == -1 and fy > 1 - 10 * REL_TOLERANCE:
            iy, fy = 0, 0.0
        else:
            return None
    elif iy + 1 >= g.height:
        if iy + 1 == g.height and fy < 10 * REL_TOLERANCE:
            iy, fy = iy - 1, 1.0
        else:
            return None
    if ix < 0 or iy < 0:
        return None
    lo, la = g.lon_shift, g.lat_shift
    vals = [(float(lo[y, x]), float(la[y, x])) for y, x in ((iy, ix), (iy, ix + 1), (iy + 1, ix), (iy + 1, ix + 1))]
    if any(not (math.isfinite(a) and math.isfinite(b)) for a, b in vals):
        return None
    m10 = fx
    m11 = m10
    m01 = 1.0 - fx
    m00 = m01
    m11 *= fy
    m01 *= fy
    gy = 1.0 - fy
    m00 *= gy
    m10 *= gy
    (f00o, f00a), (f10o, f10a), (f01o, f01a), (f11o, f11a) = vals
    return (m00 * f00o + m10 * f10o + m01 * f01o + m11 * f11o,
            m00 * f00a + m10 * f10a + m01 * f01a + m11 * f11a)


def _adjlon(lam: float) -> float:
    if abs(lam) < math.pi + 1e-12:
        return lam
    lam += math.pi
    lam -= 2 * math.pi * math.floor(lam / (2 * math.pi))
    return lam - math.pi


@dataclass(eq=False)
class HorizontalGridSet:
    """A grid file: top-level grids with their sub-grid trees, plus file metadata."""
    grids: List[SubGrid]
    name: str = ""
    source_format: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    # --- lookup -------------------------------------------------------------------------------------------
    def grid_at(self, lam: float, phi: float) -> Optional[SubGrid]:
        for g in self.grids:
            if _in_extent(lam, phi, g, g.epsilon()):
                return g.grid_at(lam, phi)
        return None

    def subgrids(self) -> List[Tuple[SubGrid, int]]:
        return [x for g in self.grids for x in g.walk()]

    def node_count(self) -> int:
        return sum(g.width * g.height for g, _ in self.subgrids())

    # --- PROJ hgridshift ----------------------------------------------------------------------------------
    def _apply_rad(self, lam: float, phi: float, inverse: bool) -> Tuple[float, float, str]:
        # PROJ prepare step for geographic input: latitude must be within ±90°, longitude is wrapped to ±180°
        if not math.isfinite(lam) or not math.isfinite(phi) or abs(phi) > math.pi / 2 + 1e-12:
            raise GridShiftError(f"无效坐标（纬度 {phi / DEG}°，经度 {lam / DEG}°）")
        lam = _adjlon(lam)
        g = self.grid_at(lam, phi)
        if g is None:
            raise GridShiftError(f"点 ({phi / DEG:.8f}, {lam / DEG:.8f}) 不在格网 {self.name} 范围内")
        eps = g.epsilon()

        def origin(grid: SubGrid) -> Tuple[float, float]:
            tl = lam - grid.west
            if tl + eps < 0:
                tl += 2 * math.pi
            elif tl - eps > grid.east - grid.west:
                tl -= 2 * math.pi
            return tl, phi - grid.south

        tb_l, tb_p = origin(g)
        t = _interpolate(tb_l, tb_p, g)
        if t is None:
            raise GridShiftError(f"点 ({phi / DEG:.8f}, {lam / DEG:.8f}) 处格网 {g.name} 无有效值")
        if not inverse:
            return _adjlon(lam + t[0]), phi + t[1], g.name
        t_l, t_p = tb_l - t[0], tb_p - t[1]
        i = MAX_ITERATIONS
        while True:
            d = _interpolate(t_l, t_p, g)
            if d is None:
                lp_l, lp_p = t_l + g.west, t_p + g.south
                ng = self.grid_at(lp_l, lp_p)
                if ng is None or ng is g:
                    break
                g = ng
                t_l, t_p = lp_l - g.west, lp_p - g.south
                tb_l, tb_p = origin(g)
                dif_l = dif_p = float("inf")
            else:
                dif_l = t_l + d[0] - tb_l
                dif_p = t_p + d[1] - tb_p
                t_l -= dif_l
                t_p -= dif_p
            i -= 1
            if not (i and dif_l * dif_l + dif_p * dif_p > TOL * TOL):
                break
        if i == 0:
            raise GridShiftError(f"点 ({phi / DEG:.8f}, {lam / DEG:.8f}) 反算迭代不收敛")
        return _adjlon(t_l + g.west), t_p + g.south, g.name

    def apply(self, lat: float, lon: float, *, inverse: bool = False) -> Tuple[float, float]:
        """Shift one point (degrees). ``inverse``: target → source datum (iterative, like PROJ)."""
        lam, phi, _ = self._apply_rad(float(lon) * DEG, float(lat) * DEG, inverse)
        return phi / DEG, lam / DEG

    def apply_detail(self, lat: float, lon: float, *, inverse: bool = False) -> Dict[str, Any]:
        lam, phi, used = self._apply_rad(float(lon) * DEG, float(lat) * DEG, inverse)
        dlon = (lam / DEG - float(lon) + 180.0) % 360.0 - 180.0  # the shift itself, also across ±180°
        return {"lat": phi / DEG, "lon": lam / DEG, "subgrid": used,
                "dlat_arcsec": (phi / DEG - float(lat)) * 3600.0, "dlon_arcsec": dlon * 3600.0}

    # --- description / storage ----------------------------------------------------------------------------
    def describe(self) -> Dict[str, Any]:
        subs = self.subgrids()
        lat_min = min(g.south for g, _ in subs) / DEG
        lat_max = max(g.north for g, _ in subs) / DEG
        lon_min = min(g.west for g, _ in subs) / DEG
        lon_max = max(g.east for g, _ in subs) / DEG
        return {"name": self.name, "format": self.source_format, "subgrid_count": len(subs),
                "top_level": len(self.grids), "max_depth": max(d for _, d in subs), "nodes": self.node_count(),
                "lat_min": lat_min, "lat_max": lat_max, "lon_min": lon_min, "lon_max": lon_max,
                "subgrids": [dict(g.describe(), depth=d) for g, d in subs], "meta": dict(self.meta)}

    def crop(self, lat_min: float, lat_max: float, lon_min: float, lon_max: float, margin_nodes: int = 1) -> "HorizontalGridSet":
        """Keep only nodes covering the box (degrees) plus ``margin_nodes``. Grids that do not intersect it are dropped
        with their sub-grids. Grid selection and interpolation for points inside the box are unchanged."""
        s, n, w, e = lat_min * DEG, lat_max * DEG, lon_min * DEG, lon_max * DEG

        def cut(g: SubGrid) -> Optional[SubGrid]:
            if g.west > e or g.east < w or g.south > n or g.north < s:
                return None
            i0 = max(0, int(math.floor((w - g.west) / g.res_x)) - margin_nodes)
            i1 = min(g.width - 1, int(math.ceil((e - g.west) / g.res_x)) + margin_nodes)
            j0 = max(0, int(math.floor((s - g.south) / g.res_y)) - margin_nodes)
            j1 = min(g.height - 1, int(math.ceil((n - g.south) / g.res_y)) + margin_nodes)
            if i1 < i0 + 1 or j1 < j0 + 1:
                i1, j1 = max(i1, min(i0 + 1, g.width - 1)), max(j1, min(j0 + 1, g.height - 1))
            west = g.west if i0 == 0 else g.west + i0 * g.res_x
            south = g.south if j0 == 0 else g.south + j0 * g.res_y
            east = g.east if i1 == g.width - 1 else g.west + i1 * g.res_x
            north = g.north if j1 == g.height - 1 else g.south + j1 * g.res_y
            out = SubGrid(g.name, west, east, south, north, g.res_x, g.res_y,
                          g.lat_shift[j0:j1 + 1, i0:i1 + 1].copy(), g.lon_shift[j0:j1 + 1, i0:i1 + 1].copy(), g.parent)
            out.children = [c for c in (cut(ch) for ch in g.children) if c is not None]
            return out

        tops = [c for c in (cut(g) for g in self.grids) if c is not None]
        if not tops:
            raise GridShiftError("格网与工程范围不相交")
        return HorizontalGridSet(tops, self.name, self.source_format, dict(self.meta))


# --- readers -----------------------------------------------------------------------------------------------
def _ntv2_str(b: bytes) -> str:
    return b.decode("latin-1").replace("\x00", " ").strip()


def read_ntv2(raw: bytes, name: str = "") -> HorizontalGridSet:
    """NTv2 (.gsb), either byte order; validated like PROJ's NTv2GridSet::open."""
    if len(raw) < 176 or raw[:8] != b"NUM_OREC":
        raise GridShiftError("不是 NTv2 文件（缺少 NUM_OREC 头）")
    if struct.unpack("<i", raw[8:12])[0] == 11:
        e = "<"
    elif struct.unpack(">i", raw[8:12])[0] == 11:
        e = ">"
    else:
        raise GridShiftError("NTv2 头 NUM_OREC 不是 11")
    ov: Dict[str, Any] = {}
    for i in range(11):
        k = _ntv2_str(raw[16 * i:16 * i + 8])
        v = raw[16 * i + 8:16 * i + 16]
        if k in ("NUM_OREC", "NUM_SREC", "NUM_FILE"):
            ov[k] = struct.unpack(e + "i", v[:4])[0]
        elif k in ("MAJOR_F", "MINOR_F", "MAJOR_T", "MINOR_T"):
            ov[k] = struct.unpack(e + "d", v)[0]
        else:
            ov[k] = _ntv2_str(v)
    if ov.get("NUM_SREC") != 11:
        raise GridShiftError("NTv2 子格网头 NUM_SREC 不是 11")
    if str(ov.get("GS_TYPE", "SECONDS")).upper() not in ("SECONDS", ""):
        raise GridShiftError(f"只支持 GS_TYPE=SECONDS（文件为 {ov.get('GS_TYPE')}）")
    nfile = int(ov.get("NUM_FILE") or 0)
    if not 1 <= nfile <= 10000:
        raise GridShiftError(f"NTv2 子格网数 {nfile} 无效")
    off = 176
    tops: List[SubGrid] = []
    by_name: Dict[str, SubGrid] = {}
    for _ in range(nfile):
        h = raw[off:off + 176]
        if len(h) < 176 or h[:8] != b"SUB_NAME":
            raise GridShiftError("NTv2 子格网头损坏（缺少 SUB_NAME）")
        sname = _ntv2_str(h[8:16])
        parent = _ntv2_str(h[24:32])
        s_lat, n_lat, e_long, w_long, dlat, dlon = (struct.unpack(e + "d", h[72 + 16 * i:80 + 16 * i])[0] for i in range(6))
        gs_count = struct.unpack(e + "I", h[168:172])[0]
        south, north = s_lat * DEG / 3600.0, n_lat * DEG / 3600.0
        east, west = -e_long * DEG / 3600.0, -w_long * DEG / 3600.0
        res_y, res_x = dlat * DEG / 3600.0, dlon * DEG / 3600.0
        if not (abs(west) <= 4 * math.pi and abs(east) <= 4 * math.pi and abs(north) <= math.pi + 1e-5
                and abs(south) <= math.pi + 1e-5 and west < east and south < north and res_x > 1e-10 and res_y > 1e-10):
            raise GridShiftError(f"NTv2 子格网 {sname or '?'} 的范围/间隔不合理")
        cols = int(abs((east - west) / res_x + 0.5) + 1)
        rows = int(abs((north - south) / res_y + 0.5) + 1)
        if gs_count // cols != rows or gs_count != rows * cols:
            raise GridShiftError(f"NTv2 子格网 {sname or '?'} 的 GS_COUNT={gs_count} 与 {cols}×{rows} 不符")
        off += 176
        nbytes = gs_count * 16
        if off + nbytes > len(raw):
            raise GridShiftError(f"NTv2 子格网 {sname or '?'} 数据不完整")
        rec = np.frombuffer(raw, dtype=e + "f4", count=gs_count * 4, offset=off).reshape(rows, cols, 4)
        off += nbytes
        # rows from south; within a row from east to west -> reverse columns
        lat_arc = rec[:, ::-1, 0].astype(np.float64)
        lon_arc_w = rec[:, ::-1, 1].astype(np.float64)
        g = SubGrid(sname, west, east, south, north, res_x, res_y,
                    (lat_arc * ARC_SECOND).astype(np.float32), (-(lon_arc_w * ARC_SECOND).astype(np.float32)),
                    "" if parent.upper() == "NONE" else parent)
        if parent in by_name:
            by_name[parent].children.append(g)
        else:
            tops.append(g)
        by_name[sname] = g
    meta = {"version": ov.get("VERSION", ""), "system_from": ov.get("SYSTEM_F", ""), "system_to": ov.get("SYSTEM_T", ""),
            "major_from": ov.get("MAJOR_F"), "minor_from": ov.get("MINOR_F"),
            "major_to": ov.get("MAJOR_T"), "minor_to": ov.get("MINOR_T"), "byte_order": "little" if e == "<" else "big"}
    return HorizontalGridSet(tops, name, "ntv2", meta)


def read_gtiff(path: Path | str, name: str = "") -> HorizontalGridSet:
    """PROJ GeoTIFF horizontal-offset grid (GTG) via rasterio, with sub-grids in extra IFDs. A damaged file raises
    GridShiftError, never a GDAL / decoding error."""
    try:
        return _read_gtiff(path, name)
    except GridShiftError:
        raise
    except Exception as exc:  # rasterio / GDAL errors, undecodable tags, malformed subdataset names
        raise GridShiftError(f"无法读取 GeoTIFF 格网（文件损坏或不是 GTG 格式）：{type(exc).__name__}: {exc}") from exc


def _read_gtiff(path: Path | str, name: str = "") -> HorizontalGridSet:
    try:
        import rasterio
        from rasterio.errors import NotGeoreferencedWarning  # noqa: F401
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise GridShiftError("读取 GeoTIFF 格网需要 rasterio（pip install -e \".[terrain]\"）") from exc
    import warnings

    path = Path(path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            with rasterio.open(path) as ds0:
                subs = sorted(ds0.subdatasets, key=lambda s: int(s.split(":")[1]))
        except rasterio.errors.RasterioIOError as exc:
            raise GridShiftError(f"无法读取 GeoTIFF：{exc}") from exc
        sources = subs or [str(path)]
        idx_lat, idx_lon, conv, positive_east = 0, 1, ARC_SECOND, True     # carried over IFDs, as in PROJ
        tops: List[SubGrid] = []
        by_name: Dict[str, SubGrid] = {}
        meta: Dict[str, Any] = {}
        for ifd, src in enumerate(sources):
            with rasterio.Env(GTIFF_POINT_GEO_IGNORE="YES"), rasterio.open(src) as ds:
                tags = ds.tags()
                if ifd == 0:
                    meta = {k: tags[k] for k in ("TYPE", "grid_name", "area_of_use", "target_crs_epsg_code",
                                                 "TIFFTAG_IMAGEDESCRIPTION", "TIFFTAG_COPYRIGHT", "TIFFTAG_DATETIME")
                            if k in tags}
                    if tags.get("TYPE") not in (None, "HORIZONTAL_OFFSET"):
                        raise GridShiftError(f"GeoTIFF 类型 {tags.get('TYPE')} 不是 HORIZONTAL_OFFSET")
                if ds.count < 2:
                    if ifd == 0:
                        raise GridShiftError("GeoTIFF 水平格网至少需要 2 个波段（纬差、经差）")
                    continue
                descs = [d or "" for d in ds.descriptions]
                if any(descs):
                    if "latitude_offset" not in descs and "longitude_offset" not in descs:
                        if ifd > 0:
                            continue
                        raise GridShiftError("GeoTIFF 有波段描述，但没有 latitude_offset / longitude_offset")
                    if ("latitude_offset" in descs) != ("longitude_offset" in descs):
                        raise GridShiftError("GeoTIFF 只有 latitude_offset 或 longitude_offset 之一")
                    idx_lat, idx_lon = descs.index("latitude_offset"), descs.index("longitude_offset")
                    pv = ds.tags(idx_lon + 1).get("positive_value", "")
                    if pv == "west":
                        positive_east = False
                    elif pv == "east":
                        positive_east = True
                    elif pv:
                        raise GridShiftError(f"不支持的 positive_value={pv!r}")
                units = ds.units
                u_lat, u_lon = (units[idx_lat] or ""), (units[idx_lon] or "")
                if u_lat != u_lon:
                    raise GridShiftError("纬差与经差波段单位不同")
                if u_lat:
                    conv = {"arc-second": ARC_SECOND, "arc-seconds per year": ARC_SECOND, "radian": 1.0,
                            "degree": DEG}.get(u_lat)
                    if conv is None:
                        raise GridShiftError(f"不支持的单位 {u_lat!r}")
                if ds.crs is not None and ds.crs.is_projected:
                    raise GridShiftError("只支持经纬度格网（投影坐标的 easting/northing_offset 格网未实现）")
                a, b, c, d, e_, f = tuple(ds.transform)[:6]
                if abs(b) > 0 or abs(d) > 0:
                    raise GridShiftError("GeoTIFF 格网不能有旋转")
                point = ds.tags().get("AREA_OR_POINT", "Area") == "Point"
                west = c if point else c + a / 2
                top = f if point else f + e_ / 2
                if not (all(map(math.isfinite, (a, c, e_, f))) and a > 1e-12 and abs(e_) > 1e-12
                        and ds.width >= 2 and ds.height >= 2):
                    raise GridShiftError(f"GeoTIFF 格网 IFD{ifd} 的间隔/尺寸不合理")
                lat_v = ds.read(idx_lat + 1).astype(np.float64)
                lon_v = ds.read(idx_lon + 1).astype(np.float64)
                rows, cols = lat_v.shape
                res_x, res_y = a, abs(e_)
                if e_ < 0:
                    north, south = top, top - (rows - 1) * res_y
                    lat_v, lon_v = lat_v[::-1], lon_v[::-1]
                else:
                    south, north = top, top + (rows - 1) * res_y
                gname = tags.get("grid_name", "")
                pname = tags.get("parent_grid_name", "")
                lon_r = (lon_v * conv).astype(np.float32)
                g = SubGrid(gname or f"IFD{ifd}", west * DEG, (west + (cols - 1) * res_x) * DEG, south * DEG, north * DEG,
                            res_x * DEG, res_y * DEG, (lat_v * conv).astype(np.float32),
                            lon_r if positive_east else -lon_r, pname)
            # insertIntoHierarchy
            if gname:
                by_name[gname] = g
            placed = False
            if pname:
                par = by_name.get(pname)
                if par is not None and par.contains(g):
                    par.children.append(g)
                    placed = True
            elif gname:
                tops.append(g)
                placed = True
            if not placed:
                for cand in tops:
                    if cand.contains(g):
                        cand.insert(g)
                        placed = True
                        break
                if not placed:
                    tops.append(g)
    if not tops:
        raise GridShiftError("GeoTIFF 中没有可用的水平格网")
    return HorizontalGridSet(tops, name, "gtiff", meta)


def read_grid(path: Path | str, fmt: str = "auto") -> HorizontalGridSet:
    """Read an NTv2 (.gsb) or GeoTIFF (.tif/.tiff) horizontal grid; ``fmt`` = auto / ntv2 / gtiff."""
    path = Path(path)
    if not path.is_file():
        raise GridShiftError(f"格网文件不存在：{path}")
    raw = path.read_bytes()
    if fmt == "auto":
        if raw[:8] == b"NUM_OREC":
            fmt = "ntv2"
        elif raw[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
            fmt = "gtiff"
        else:
            raise GridShiftError(f"无法识别格网格式（{path.name}）；支持 NTv2 .gsb 与 GeoTIFF")
    if fmt not in FORMATS:
        raise GridShiftError(f"格网格式只能是 {'/'.join(FORMATS)}")
    gs = read_ntv2(raw, path.stem) if fmt == "ntv2" else read_gtiff(path, path.stem)
    gs.meta.update(source_file=path.name, source_sha256=hashlib.sha256(raw).hexdigest(), source_bytes=len(raw))
    return gs


# --- storage ----------------------------------------------------------------------------------------------
def _pack(a: np.ndarray) -> str:
    return base64.b64encode(zlib.compress(np.ascontiguousarray(a, dtype="<f4").tobytes(), 6)).decode("ascii")


def _unpack(s: str, rows: int, cols: int) -> np.ndarray:
    return np.frombuffer(zlib.decompress(base64.b64decode(s)), dtype="<f4").reshape(rows, cols).copy()


def grid_to_record(gs: HorizontalGridSet) -> Dict[str, Any]:
    """JSON-safe record (float32 radians, zlib + base64; bit-identical after a round trip)."""
    if gs.node_count() > MAX_STORED_NODES:
        raise GridShiftError(f"格网节点数 {gs.node_count()} 过多，请裁剪到工程范围后再导入")

    def enc(g: SubGrid) -> Dict[str, Any]:
        return {"name": g.name, "parent": g.parent, "west": g.west, "east": g.east, "south": g.south, "north": g.north,
                "res_x": g.res_x, "res_y": g.res_y, "rows": g.height, "cols": g.width,
                "lat_shift": _pack(g.lat_shift), "lon_shift": _pack(g.lon_shift), "children": [enc(c) for c in g.children]}

    return {"schema": 1, "kind": "horizontal_grid_shift", "name": gs.name, "format": gs.source_format,
            "units": "radians (float32), longitude positive east", "grids": [enc(g) for g in gs.grids],
            "meta": {k: v for k, v in gs.meta.items() if isinstance(v, (str, int, float, bool)) or v is None}}


def grid_from_record(rec: Mapping[str, Any]) -> HorizontalGridSet:
    def dec(d: Mapping[str, Any]) -> SubGrid:
        r, c = int(d["rows"]), int(d["cols"])
        g = SubGrid(str(d["name"]), float(d["west"]), float(d["east"]), float(d["south"]), float(d["north"]),
                    float(d["res_x"]), float(d["res_y"]), _unpack(d["lat_shift"], r, c), _unpack(d["lon_shift"], r, c),
                    str(d.get("parent") or ""))
        g.children = [dec(x) for x in d.get("children") or []]
        return g

    return HorizontalGridSet([dec(x) for x in rec["grids"]], str(rec.get("name") or ""), str(rec.get("format") or ""),
                             dict(rec.get("meta") or {}))


# --- project integration ----------------------------------------------------------------------------------
def _point_latlon(p: Mapping[str, Any], tm: Optional[Mapping[str, Any]]) -> Optional[Tuple[float, float]]:
    from .tmcrs import tm_inverse
    if tm is not None and p.get("E") is not None and p.get("N") is not None:
        return tuple(tm_inverse(float(p["E"]), float(p["N"]), tm))
    if p.get("lat") is not None and p.get("lon") is not None:
        return float(p["lat"]), float(p["lon"])
    return None


def import_project_grid(project_path: Path | str, grid_path: Path | str, *, fmt: str = "auto", margin_deg: float = 0.1,
                        project_id: Optional[str] = None) -> Dict[str, Any]:
    """Read a grid, crop it to the project points (+ ``margin_deg``) and store it as metadata ``horizontal_grid``.
    Every point must be inside the grid."""
    from .store import load_project, update_project_metadata
    from .tmcrs import tm_params

    gs = read_grid(grid_path, fmt)
    project = load_project(project_path, project_id)
    tm = tm_params(project.get("crs"))
    ll = [(str(p["name"]), x) for p in project.get("points") or [] if (x := _point_latlon(p, tm)) is not None]
    if not ll:
        raise GridShiftError("工程点没有经纬度，且 CRS 不是横轴墨卡托投影，无法确定格网范围")
    lats, lons = [x[0] for _, x in ll], [x[1] for _, x in ll]
    m = float(margin_deg)
    if not math.isfinite(m) or m < 0:
        raise GridShiftError(f"裁剪边距 {margin_deg} 无效（应为不小于 0 的度数）")
    crop = gs.crop(min(lats) - m, max(lats) + m, min(lons) - m, max(lons) + m)
    bad = []
    for name, (la, lo) in ll:
        try:
            crop.apply(la, lo)
        except GridShiftError:
            bad.append(name)
    if bad:
        raise GridShiftError("以下工程点不在格网有效范围内：" + ", ".join(bad[:20]))
    rec = grid_to_record(crop)
    full = gs.describe()
    rec["imported_from"] = {"file": Path(grid_path).name, "margin_deg": m,
                            "full_grid": {k: full[k] for k in ("subgrid_count", "nodes", "lat_min", "lat_max", "lon_min", "lon_max")},
                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    update_project_metadata(project_path, {"horizontal_grid": rec}, project_id=project_id)
    return crop.describe()


def project_grid(project_path: Path | str, project_id: Optional[str] = None) -> Optional[HorizontalGridSet]:
    from .store import load_project
    rec = (load_project(project_path, project_id).get("metadata") or {}).get("horizontal_grid")
    return grid_from_record(rec) if rec else None


def clear_project_grid(project_path: Path | str, project_id: Optional[str] = None) -> None:
    from .store import update_project_metadata
    update_project_metadata(project_path, {"horizontal_grid": None}, project_id=project_id)


def _ntv2_ellipsoid(meta: Mapping[str, Any], side: str) -> Optional[Tuple[float, float]]:
    a, b = meta.get(f"major_{side}"), meta.get(f"minor_{side}")
    if not a or not b:
        return None
    return float(a), float(b)


def _ground_shift_m(lat_deg: float, dlat_arcsec: float, dlon_arcsec: float, ell) -> float:
    """Length of the grid shift on the ellipsoid: hypot(M dphi, N cos(phi) dlambda). For shifts of a few hundred
    metres the omitted curvature terms are far below a millimetre."""
    phi = math.radians(lat_deg)
    e2 = ell.f * (2 - ell.f)
    w = math.sqrt(1 - e2 * math.sin(phi) ** 2)
    n_rad = ell.a / w
    m_rad = ell.a * (1 - e2) / w ** 3
    k = math.pi / (180 * 3600)
    return math.hypot(m_rad * dlat_arcsec * k, n_rad * math.cos(phi) * dlon_arcsec * k)


def transform_project_grid(path: Any, grid: Optional[HorizontalGridSet] = None, *, inverse: bool = False,
                           target_crs: Optional[str] = None, out_path: Any = None, dry_run: bool = False,
                           overwrite: bool = False) -> Dict[str, Any]:
    """Apply a horizontal grid shift to every point (heights unchanged: the shift is 2-D, as PROJ hgridshift) and
    re-map 3-D GNSS baselines through both end points. ``grid`` defaults to the grid stored in the project. Writes a new
    project unless ``dry_run``; the audit record goes to ``metadata.datum_transformations``."""
    from .geodesy import get_ellipsoid
    from .helmert import geocentric_to_geodetic, geodetic_to_geocentric
    from .store import load_project, save_project
    from .tmcrs import tm_forward, tm_params

    project = load_project(path)
    if grid is None:
        rec = (project.get("metadata") or {}).get("horizontal_grid")
        if not rec:
            raise GridShiftError("工程中没有导入水平格网（ctrlnet gridshift import），也没有给出格网文件")
        grid = grid_from_record(rec)
    src_crs = project.get("crs")
    dst_crs = target_crs or src_crs
    src_tm, dst_tm = tm_params(src_crs), tm_params(dst_crs)
    if dst_tm is None and dst_crs not in (None, "") and str(dst_crs).upper() != "LOCAL":
        raise GridShiftError(f"目标 CRS {dst_crs} 不是支持的横轴墨卡托投影")
    warnings_: List[str] = []
    sides = ("to", "from") if inverse else ("from", "to")
    src_ell_name = src_tm["ellipsoid"] if src_tm else None
    dst_ell_name = dst_tm["ellipsoid"] if dst_tm else src_ell_name
    for label, crs, ell_name, side in (("工程 CRS", src_crs, src_ell_name, sides[0]), ("目标 CRS", dst_crs, dst_ell_name, sides[1])):
        ab = _ntv2_ellipsoid(grid.meta, side)
        if ab is None or ell_name is None:
            continue
        el = get_ellipsoid(ell_name)
        if abs(el.a - ab[0]) > 1e-3 or abs(el.a * (1 - el.f) - ab[1]) > 1e-3:
            sysname = grid.meta.get(f"system_{side}") or ""
            warnings_.append(f"{label} {crs} 的椭球（{ell_name}，a={el.a}）与格网文件头的{'源' if side == 'from' else '目标'}"
                             f"椭球（{sysname} a={ab[0]}, b={ab[1]}）不一致——请确认 CRS 与格网方向")
    src_ell = get_ellipsoid(src_ell_name or "WGS84")
    dst_ell = get_ellipsoid(dst_ell_name or src_ell_name or "WGS84")

    rows: List[Dict[str, Any]] = []
    problems: List[str] = []
    new_points: List[Dict[str, Any]] = []
    ecef_src: Dict[str, np.ndarray] = {}
    used: Dict[str, int] = {}
    for p in project.get("points") or []:
        name = str(p["name"])
        meta = dict(p.get("metadata") or {})
        ll = _point_latlon(p, src_tm)
        if ll is None:
            problems.append(f"{name}：没有经纬度且工程 CRS 不是横轴墨卡托投影")
            continue
        try:
            d = grid.apply_detail(ll[0], ll[1], inverse=inverse)
        except GridShiftError as exc:
            problems.append(f"{name}：{exc}")
            continue
        used[d["subgrid"]] = used.get(d["subgrid"], 0) + 1
        h = meta.get("h_ell")
        if h is None and p.get("elevation_m") is not None:
            h = float(p["elevation_m"]) + float(meta.get("zeta_m") or 0.0)
        h = 0.0 if h is None else float(h)
        ecef_src[name] = geodetic_to_geocentric(ll[0], ll[1], h, src_ell)
        if dst_tm is not None:
            e_t, n_t = tm_forward(d["lat"], d["lon"], dst_tm)
        else:
            e_t, n_t = p.get("E"), p.get("N")
        q = dict(p)
        q.update({"E": e_t, "N": n_t, "lat": d["lat"], "lon": d["lon"]})
        if meta.get("ecef") is not None:
            meta["ecef"] = [float(v) for v in geodetic_to_geocentric(d["lat"], d["lon"], h, dst_ell)]
        q["metadata"] = meta
        new_points.append(q)
        rows.append({"name": name, "subgrid": d["subgrid"], "lat": ll[0], "lon": ll[1], "lat_new": d["lat"], "lon_new": d["lon"],
                     "dlat_arcsec": d["dlat_arcsec"], "dlon_arcsec": d["dlon_arcsec"], "E": p.get("E"), "N": p.get("N"),
                     "E_new": e_t, "N_new": n_t,
                     "dE_m": None if p.get("E") is None or e_t is None else float(e_t) - float(p["E"]),
                     "dN_m": None if p.get("N") is None or n_t is None else float(n_t) - float(p["N"]), "dh_m": 0.0,
                     "shift_m": _ground_shift_m(ll[0], d["dlat_arcsec"], d["dlon_arcsec"], src_ell)})
    if problems:
        raise GridShiftError("格网转换失败（未写入）：\n" + "\n".join(problems))

    def T(x: np.ndarray) -> np.ndarray:
        lat, lon, h = geocentric_to_geodetic(x, src_ell)
        la, lo = grid.apply(lat, lon, inverse=inverse)
        return geodetic_to_geocentric(la, lo, h, dst_ell)

    n_gnss = 0
    scenarios = []
    for sc in project.get("scenarios") or []:
        sc = dict(sc)
        obs_out = []
        for o in sc.get("observations") or []:
            o = dict(o)
            if str(o.get("kind")) == "gnss3d" and all(o.get(k) is not None for k in ("dX", "dY", "dZ")):
                xf = ecef_src.get(str(o.get("from")))
                if xf is None:
                    raise GridShiftError(f"GNSS 基线 {o.get('from')}–{o.get('to')} 的起点不在工程点中，无法转换")
                v = np.array([o["dX"], o["dY"], o["dZ"]], dtype=float)
                try:
                    v_new = T(xf + v) - T(xf)
                    if o.get("cov") is not None:
                        mid = xf + v / 2
                        J = np.column_stack([(T(mid + dv) - T(mid - dv)) / 2.0 for dv in np.eye(3)])
                        o["cov"] = (J @ np.asarray(o["cov"], dtype=float) @ J.T).tolist()
                except GridShiftError as exc:
                    raise GridShiftError(f"GNSS 基线 {o.get('from')}–{o.get('to')}：{exc}") from exc
                o["dX"], o["dY"], o["dZ"] = (float(x) for x in v_new)
                n_gnss += 1
            obs_out.append(o)
        sc["observations"] = obs_out
        scenarios.append(sc)
    imported = ((project.get("metadata") or {}).get("horizontal_grid") or {}).get("imported_from") or {}
    record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": "grid_shift",
              "grid": {"name": grid.name, "format": grid.source_format, "file": grid.meta.get("source_file") or imported.get("file"),
                       "sha256": grid.meta.get("source_sha256"), "system_from": grid.meta.get("system_from"),
                       "system_to": grid.meta.get("system_to"), "subgrids_used": used,
                       "description": grid.meta.get("TIFFTAG_IMAGEDESCRIPTION")},
              "direction": "inverse" if inverse else "forward", "source_crs": src_crs, "target_crs": dst_crs,
              "source_ellipsoid": src_ell.name, "target_ellipsoid": dst_ell.name, "points": len(new_points),
              "gnss3d_baselines": n_gnss, "source_project": str(path), "heights": "unchanged (2-D grid shift)"}
    # the grid's own shift on the ground (source ellipsoid, local radii); not the E/N difference, which mixes in
    # a change of projection / false easting when target_crs differs
    shifts = [r["shift_m"] for r in rows]
    summary: Dict[str, Any] = {"record": record, "rows": rows, "dry_run": bool(dry_run),
                               "max_horizontal_shift_m": max(shifts) if shifts else None, "warnings": warnings_}
    if any((o.get("metadata") or {}).get("reduction") for sc in scenarios for o in sc["observations"]) and dst_crs != src_crs:
        summary["warnings"].append("工程含已归算至原投影面的观测（metadata.reduction）；更换 CRS 后需重新归算原始观测")
    if dry_run:
        return summary
    if out_path is None:
        raise GridShiftError("写入需要 out_path（不会原地修改工程）")
    if Path(out_path).resolve() == Path(path).resolve():
        raise GridShiftError("out_path 不能与源工程相同（不原地修改）")
    payload = dict(project)
    payload.pop("id", None)
    payload["crs"] = dst_crs
    payload["points"] = new_points
    payload["scenarios"] = scenarios
    meta = dict(project.get("metadata") or {})
    meta.pop("horizontal_grid", None)        # the grid belongs to the source datum
    meta["datum_transformations"] = list(meta.get("datum_transformations") or []) + [record]
    payload["metadata"] = meta
    if Path(out_path).exists() and not overwrite:
        raise GridShiftError(f"{out_path} 已存在；如需覆盖请加 --overwrite")
    if Path(out_path).exists():
        Path(out_path).unlink()
    saved = save_project(out_path, payload)
    summary.update({"out_path": str(out_path), "project_id": saved["id"]})
    return summary


__all__ = ["GridShiftError", "SubGrid", "HorizontalGridSet", "read_ntv2", "read_gtiff", "read_grid", "FORMATS",
           "grid_to_record", "grid_from_record", "import_project_grid", "project_grid", "clear_project_grid",
           "transform_project_grid"]
