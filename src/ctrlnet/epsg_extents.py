"""EPSG area-of-use polygons for the built-in transformation library.

The polygons come from the EPSG registry API, not from proj.db: proj.db's ``extent`` table only holds bounding
boxes. ``scripts/helmert_library_build.py`` checks each one against the proj.db bounding box, quantises it to 1e-5°,
delta-encodes and compresses it. Point tests use the even–odd rule over all rings of a polygon (holes included). A
point is inside a multipolygon if it is inside any of its parts. Polygons that cross the antimeridian are stored by
EPSG with longitudes beyond ±180° (e.g. extent 2423 reaches 190.4°), so lon ± 360° are tried as well.
"""
from __future__ import annotations

import base64
import json
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

_PATH = Path(__file__).with_name("epsg_extent_polygons.json")


@lru_cache(maxsize=1)
def _load() -> Dict[str, Any]:
    return json.loads(_PATH.read_text(encoding="utf-8"))


def provenance() -> Dict[str, Any]:
    return dict(_load()["provenance"])


class ExtentPolygon:
    def __init__(self, rec: Dict[str, Any], q: float):
        self.code = int(rec["code"])
        self.name = str(rec["name"])
        self.revision_date = rec.get("revision_date")
        self.bbox = list(rec["bbox"])
        self.lon_range = list(rec["lon_range"])
        self.lat_range = list(rec["lat_range"])
        raw = np.frombuffer(zlib.decompress(base64.b64decode(rec["data"])), dtype="<i4").reshape(-1, 2).astype(np.int64)
        self.polygons: List[List[np.ndarray]] = []
        pos = 0
        lengths = iter(rec["ring_lengths"])
        for nrings in rec["polygon_ring_counts"]:
            rings = []
            for _ in range(nrings):
                n = next(lengths)
                rings.append(np.cumsum(raw[pos:pos + n], axis=0) * q)
                pos += n
            self.polygons.append(rings)
        if pos != len(raw):
            raise ValueError(f"EPSG extent {self.code}: polygon data length mismatch")

    @property
    def vertex_count(self) -> int:
        return sum(len(r) for p in self.polygons for r in p)

    @staticmethod
    def _in_ring(ring: np.ndarray, lat: float, lon: float) -> bool:
        x0, y0 = ring[:-1, 0], ring[:-1, 1]
        x1, y1 = ring[1:, 0], ring[1:, 1]
        cross = (y0 > lat) != (y1 > lat)
        if not cross.any():
            return False
        x0, y0, x1, y1 = x0[cross], y0[cross], x1[cross], y1[cross]
        xi = x0 + (lat - y0) * (x1 - x0) / (y1 - y0)
        return bool(np.count_nonzero(lon < xi) % 2)

    def contains(self, lat: float, lon: float) -> bool:
        lat, lon = float(lat), float(lon)
        if not self.lat_range[0] <= lat <= self.lat_range[1]:
            return False
        for x in (lon, lon + 360.0, lon - 360.0):
            if not self.lon_range[0] <= x <= self.lon_range[1]:
                continue
            for rings in self.polygons:
                if sum(self._in_ring(r, lat, x) for r in rings) % 2:
                    return True
        return False

    def summary(self) -> Dict[str, Any]:
        return {"code": self.code, "name": self.name, "revision_date": self.revision_date, "bbox": self.bbox,
                "parts": len(self.polygons), "vertices": self.vertex_count}


@lru_cache(maxsize=64)
def extent_polygon(code: int) -> Optional[ExtentPolygon]:
    data = _load()
    rec = data["extents"].get(str(int(code)))
    if rec is None:
        return None
    return ExtentPolygon(rec, float(data["provenance"]["quantisation_deg"]))


__all__ = ["ExtentPolygon", "extent_polygon", "provenance"]
