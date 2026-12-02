"""Local mock XYZ / WMTS (KVP + RESTful) tile servers for the tile-source tests (no network)."""
from __future__ import annotations

import io
import math
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import Image

ORIGIN = 20037508.342789244
R = 6378137.0
GOOD_KEY = "k-test-123456"


def _png(arr) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr.astype("uint8"), "RGB").save(buf, format="PNG")
    return buf.getvalue()


def world_colour(lon, lat):
    """Smooth colour field of the world: lets tests compare a reprojected tile with a natively rendered one."""
    r = (lon + 180.0) / 360.0 * 255.0
    g = (lat + 90.0) / 180.0 * 255.0
    b = 128.0 + 100.0 * np.sin(np.radians(lon * 3.0)) * np.cos(np.radians(lat * 2.0))
    r, g, b = np.broadcast_arrays(r, g, b)
    return np.stack([r, g, b], axis=-1)


def mercator_tile(z, x, y, size=256, sub=None):
    """Tile of the Web-Mercator pyramid; ``sub=(x0, y0, n)`` renders a 1/n part (for 512 px tiles use size=512)."""
    n = 2 ** z
    span = 2 * ORIGIN / n
    xm = -ORIGIN + x * span + (np.arange(size) + 0.5) / size * span
    ym = ORIGIN - y * span - (np.arange(size) + 0.5) / size * span
    lon = np.degrees(xm / R)
    lat = np.degrees(2 * np.arctan(np.exp(ym / R)) - math.pi / 2)
    return world_colour(lon[None, :], lat[:, None])


def geographic_tile(level, col, row, size=256):
    """Level L of the 2:1 world pyramid (2^L x 2^(L-1) tiles, top-left lat 90 / lon -180)."""
    span = 180.0 / 2 ** (level - 1)
    lon = -180.0 + col * span + (np.arange(size) + 0.5) / size * span
    lat = 90.0 - row * span - (np.arange(size) + 0.5) / size * span
    return world_colour(lon[None, :], lat[:, None])


CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.0.0">
 <ows:ServiceIdentification><ows:Title>Mock WMTS</ows:Title><ows:Fees>none</ows:Fees><ows:AccessConstraints>Test data only</ows:AccessConstraints></ows:ServiceIdentification>
 <ows:ServiceProvider><ows:ProviderName>Mock Provider 地图</ows:ProviderName></ows:ServiceProvider>
 <ows:OperationsMetadata>
  <ows:Operation name="GetCapabilities"><ows:DCP><ows:HTTP><ows:Get xlink:href="{base}/wmts?"/></ows:HTTP></ows:DCP></ows:Operation>
  <ows:Operation name="GetTile"><ows:DCP><ows:HTTP><ows:Get xlink:href="{base}/wmts?"><ows:Constraint name="GetEncoding"><ows:AllowedValues><ows:Value>KVP</ows:Value></ows:AllowedValues></ows:Constraint></ows:Get></ows:HTTP></ows:DCP></ows:Operation>
 </ows:OperationsMetadata>
 <Contents>
  <Layer><ows:Title>Imagery (3857)</ows:Title><ows:Abstract>mock</ows:Abstract><ows:Identifier>img</ows:Identifier>
   <ows:WGS84BoundingBox><ows:LowerCorner>-180 -85</ows:LowerCorner><ows:UpperCorner>180 85</ows:UpperCorner></ows:WGS84BoundingBox>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>w</TileMatrixSet></TileMatrixSetLink>
   <ResourceURL format="image/png" resourceType="tile" template="{base}/rest/img/{{Style}}/{{TileMatrixSet}}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png"/>
  </Layer>
  <Layer><ows:Title>Imagery 512 (3857)</ows:Title><ows:Identifier>img512</ows:Identifier>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>w512</TileMatrixSet></TileMatrixSetLink></Layer>
  <Layer><ows:Title>CGCS2000 imagery (c)</ows:Title><ows:Identifier>img_c</ows:Identifier>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>c</TileMatrixSet></TileMatrixSetLink></Layer>
  <Layer><ows:Title>Gauss-Kruger only</ows:Title><ows:Identifier>gk</ows:Identifier>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>gk</TileMatrixSet></TileMatrixSetLink></Layer>
  <TileMatrixSet><ows:Identifier>w</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::3857</ows:SupportedCRS>{w}</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>w512</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::3857</ows:SupportedCRS>{w512}</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>c</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::4490</ows:SupportedCRS>{c}</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>gk</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::4528</ows:SupportedCRS>
   <TileMatrix><ows:Identifier>0</ows:Identifier><ScaleDenominator>1000000</ScaleDenominator><TopLeftCorner>0 0</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight><MatrixWidth>4</MatrixWidth><MatrixHeight>4</MatrixHeight></TileMatrix></TileMatrixSet>
 </Contents>
</Capabilities>"""


def _tm(ident, scale, tl, tile, w, h):
    return (f"<TileMatrix><ows:Identifier>{ident}</ows:Identifier><ScaleDenominator>{scale}</ScaleDenominator>"
            f"<TopLeftCorner>{tl}</TopLeftCorner><TileWidth>{tile}</TileWidth><TileHeight>{tile}</TileHeight>"
            f"<MatrixWidth>{w}</MatrixWidth><MatrixHeight>{h}</MatrixHeight></TileMatrix>")


def caps_xml(base):
    w = "".join(_tm(f"EPSG:3857:{z}", 559082264.0287178 / 2 ** z, f"-{ORIGIN} {ORIGIN}", 256, 2 ** z, 2 ** z) for z in range(0, 13))
    w512 = "".join(_tm(str(k), 559082264.0287178 / 2 ** (k + 1), f"-{ORIGIN} {ORIGIN}", 512, 2 ** k, 2 ** k) for k in range(0, 11))
    c = "".join(_tm(str(L), 2.958293554545656e8 / 2 ** (L - 1), "90.0 -180.0", 256, 2 ** L, 2 ** (L - 1)) for L in range(1, 14))
    return CAPS.format(base=base, w=w, w512=w512, c=c)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # silence
        pass

    def _send(self, code, body=b"", ctype="image/png", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _exception(self, code, ecode, text, status=400):
        xml = (f'<?xml version="1.0"?><ExceptionReport xmlns="http://www.opengis.net/ows/1.1" version="1.1.0">'
               f'<Exception exceptionCode="{ecode}"><ExceptionText>{text}</ExceptionText></Exception></ExceptionReport>')
        self._send(status, xml.encode(), "text/xml")

    def do_GET(self):  # noqa: N802
        srv = self.server
        srv.log.append(self.path)
        sp = urlsplit(self.path)
        parts = [p for p in sp.path.split("/") if p]
        q = {k.lower(): v[0] for k, v in parse_qs(sp.query).items()}
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            if parts[:1] == ["xyz"] or parts[:1] == ["xyz512"] or parts[:1] == ["tms"]:
                if q.get("tk") not in (None, GOOD_KEY) or (srv.require_key and q.get("tk") != GOOD_KEY):
                    return self._send(403, b"forbidden", "text/plain")
                z, x, y = int(parts[1]), int(parts[2]), int(parts[3].split(".")[0])
                if parts[0] == "tms":
                    y = 2 ** z - 1 - y
                size = 512 if parts[0] == "xyz512" else 256
                zz = z if size == 512 else z
                return self._send(200, _png(mercator_tile(zz, x, y, size)))
            if parts[:1] == ["geo"]:  # geographic XYZ, level = z
                z, x, y = int(parts[1]), int(parts[2]), int(parts[3].split(".")[0])
                return self._send(200, _png(geographic_tile(z + 1, x, y)))
            if parts[:1] == ["rest"]:
                _, layer, style, tms, tm, row, col = parts[:7]
                z = int(tm.split(":")[-1])
                return self._send(200, _png(mercator_tile(z, int(col.split(".")[0]), int(row), 256)))
            if parts[:1] == ["wmts"]:
                if srv.require_key and q.get("tk") != GOOD_KEY:
                    return self._exception(403, "InvalidParameterValue", "invalid key tk", 403)
                if q.get("request", "").lower() == "getcapabilities":
                    return self._send(200, caps_xml(base).encode(), "application/xml")
                if q.get("request", "").lower() == "gettile":
                    tms, tm, row, col = q["tilematrixset"], q["tilematrix"], int(q["tilerow"]), int(q["tilecol"])
                    lay = q["layer"]
                    if (lay, tms) == ("img", "w"):
                        z = int(tm.split(":")[-1])
                        if not (0 <= row < 2 ** z and 0 <= col < 2 ** z):
                            return self._exception(400, "TileOutOfRange", "TILEROW/TILECOL out of range")
                        return self._send(200, _png(mercator_tile(z, col, row)))
                    if (lay, tms) == ("img512", "w512"):
                        k = int(tm)
                        return self._send(200, _png(mercator_tile(k, col, row, 512)))
                    if (lay, tms) == ("img_c", "c"):
                        return self._send(200, _png(geographic_tile(int(tm), col, row)))
                    return self._exception(400, "InvalidParameterValue", "unknown layer or matrix set")
            if parts[:1] == ["slow"]:
                time.sleep(float(parts[1]) if len(parts) > 1 else 3)
                return self._send(200, _png(mercator_tile(0, 0, 0)))
            if parts[:1] == ["status"]:
                code = int(parts[1])
                return self._send(code, b"nope", "text/plain")
            if parts[:1] == ["xml200"]:
                return self._exception(200, "NoApplicableCode", "backend failed", 200)
            if parts[:1] == ["text200"]:
                return self._send(200, b"<html>login</html>", "text/html")
            if parts[:1] == ["redirect"]:
                return self._send(302, b"", "text/plain", {"Location": "http://169.254.169.254/latest/meta-data"})
            if parts[:1] == ["big"]:
                return self._send(200, b"\x89PNG" + b"0" * 7_000_000)
            self._send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError):
            pass


class MockServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, require_key=False):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.log, self.require_key = [], require_key
        self._t = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self.shutdown()
        self.server_close()
