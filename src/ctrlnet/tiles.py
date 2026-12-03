"""离线 PNG/JPEG MBTiles：公共 API 使用 XYZ，数据库使用 TMS 行号。"""
import io
import math
import sqlite3
from pathlib import Path
from PIL import Image
import numpy as np

WEB_MERCATOR_LIMIT = math.pi * 6378137


def xyz_to_tms(z, y):
    if not isinstance(z, int) or not isinstance(y, int) or not 0 <= z <= 30 or not 0 <= y < 2**z:
        raise ValueError('非法瓦片坐标')
    return 2**z-1-y


tms_to_xyz = xyz_to_tms


def raster_tile_format(data, *, require_256=False):
    """Identify supported raster payloads independently of cache metadata."""
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in ('PNG', 'JPEG'):
            raise ValueError('需要 PNG/JPEG')
        if require_256 and image.size != (256, 256):
            raise ValueError('需要 256px PNG/JPEG')
        image.load()
        return 'jpg' if image.format == 'JPEG' else 'png'


class MBTiles:
    def __init__(self, path, *, readonly=False):
        path = Path(path).resolve()
        self.readonly = readonly
        self.connection = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True) if readonly else sqlite3.connect(path)
        if not readonly:
            self.connection.executescript('CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT); CREATE TABLE IF NOT EXISTS tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, PRIMARY KEY(zoom_level,tile_column,tile_row));')
            self.connection.executemany('INSERT OR IGNORE INTO metadata VALUES (?,?)',
                                        [('format', 'png'), ('type', 'baselayer'), ('version', '1.3'), ('name', path.stem)])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if args[0] is None and not self.readonly:
            self.connection.commit()
        self.connection.close()

    def set_metadata(self, values):
        self.connection.executemany('INSERT OR REPLACE INTO metadata VALUES (?,?)', [(k, str(v)) for k, v in values.items()])

    @property
    def metadata(self):
        return dict(self.connection.execute('SELECT name,value FROM metadata'))

    def put_tile(self, z, x, y, data):
        row = xyz_to_tms(z, y)
        if not 0 <= x < 2**z:
            raise ValueError('非法 x')
        tile_format = raster_tile_format(data, require_256=True)
        existing_format = self.metadata.get('format', 'png')
        if existing_format == 'jpeg':
            existing_format = 'jpg'
        if existing_format != tile_format:
            if self.connection.execute('SELECT 1 FROM tiles LIMIT 1').fetchone():
                raise ValueError('不能混用 PNG/JPEG 瓦片')
            self.set_metadata({'format': tile_format})
        self.connection.execute('INSERT OR REPLACE INTO tiles VALUES (?,?,?,?)', (z, x, row, data))

    def get_tile(self, z, x, y):
        row = xyz_to_tms(z, y)
        if not 0 <= x < 2**z:
            raise ValueError('非法 x')
        result = self.connection.execute('SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?', (z, x, row)).fetchone()
        return None if result is None else bytes(result[0])

    def export_xyz(self, directory):
        root = Path(directory)
        count = 0
        for z, x, row, data in self.connection.execute('SELECT * FROM tiles ORDER BY zoom_level,tile_column,tile_row'):
            extension = raster_tile_format(data)
            path = root/str(z)/str(x)/f'{tms_to_xyz(z, row)}.{extension}'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            count += 1
        return count


def image_to_mbtiles(image, bounds, zooms, path, *, max_tiles=4096):
    """北向上 EPSG:3857 影像边界 (west,south,east,north)，像素角点约定。

    DEM/扫描图须先重投影为该坐标系。范围外保持透明；按目标像素中心双线性采样。
    """
    west, south, east, north = map(float, bounds)
    limit = WEB_MERCATOR_LIMIT
    if not np.isfinite(bounds).all() or not -limit <= west < east <= limit or not -limit <= south < north <= limit:
        raise ValueError('需要有效 EPSG:3857 边界')
    source = image.convert('RGBA')
    jobs = []
    for z in sorted(set(zooms)):
        xyz_to_tms(z, 0)
        n = 2**z
        span = 2*limit/n
        x0, x1 = max(0, math.floor((west+limit)/span)), min(n-1, math.ceil((east+limit)/span)-1)
        y0, y1 = max(0, math.floor((limit-north)/span)), min(n-1, math.ceil((limit-south)/span)-1)
        if len(jobs)+(x1-x0+1)*(y1-y0+1) > max_tiles:
            raise ValueError('瓦片数量超过上限')
        jobs.extend((z,x,y) for x in range(x0,x1+1) for y in range(y0,y1+1))
    if not jobs:
        raise ValueError('至少指定一个 zoom')
    with MBTiles(path) as db:
        lon = lambda v: v/limit*180
        lat = lambda v: math.degrees(math.atan(math.sinh(v/6378137)))
        db.set_metadata({'minzoom': min(j[0] for j in jobs), 'maxzoom': max(j[0] for j in jobs), 'bounds': ','.join(map(str,(lon(west),lat(south),lon(east),lat(north))))})
        for z, x, y in jobs:
            span = 2*limit/2**z
            left, top = -limit+x*span, limit-y*span
            sx, sy = source.width/(east-west), source.height/(north-south)
            tile = source.transform((256,256), Image.Transform.AFFINE, (span/256*sx,0,(left-west)*sx,0,span/256*sy,(north-top)*sy), Image.Resampling.BILINEAR, fillcolor=(0,0,0,0))
            buf = io.BytesIO()
            tile.save(buf, format='PNG', optimize=True)
            db.put_tile(z,x,y,buf.getvalue())
    return len(jobs)


def render_native_overlay(path, bounds, crs, size=512):
    """把本地 MBTiles 重投影为工程平面预览，供现有 CRS.Simple 图层使用。"""
    import rasterio
    from rasterio.transform import from_bounds
    from rasterio.warp import reproject, Resampling
    target = np.zeros((4, size, size), dtype=np.uint8)
    with rasterio.open(path) as src:
        for i in range(min(src.count, 4)):
            reproject(rasterio.band(src, i+1), target[i], src_transform=src.transform,
                      src_crs=src.crs, dst_transform=from_bounds(*bounds, size, size),
                      dst_crs=crs, resampling=Resampling.bilinear)
        if src.count < 4:
            mask = src.dataset_mask()
            reproject(mask, target[3], src_transform=src.transform, src_crs=src.crs,
                      dst_transform=from_bounds(*bounds, size, size), dst_crs=crs)
    buf = io.BytesIO()
    Image.fromarray(np.moveaxis(target, 0, -1)).save(buf, format='PNG')
    return buf.getvalue()


def orthophoto_to_mbtiles(source, path, zooms=None, *, attribution, max_tiles=4096, display_range=None, fit_tile_budget=False):
    """Warp a local RGB/RGBA, grayscale or palette GeoTIFF into bounded, transparent PNG tiles.

    No remote sources or overwrite. Publish only a complete cache; retain nodata and
    alpha through GDAL's warped VRT rather than allocating the full warped raster.
    """
    import os
    import tempfile
    import rasterio
    from rasterio.enums import ColorInterp, MaskFlags, Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.warp import calculate_default_transform, transform_bounds

    source, path = Path(source), Path(path)
    if not source.is_file():
        raise ValueError('需要本地 GeoTIFF 文件')
    if path.exists():
        raise ValueError('输出文件已存在')
    if not attribution or not attribution.strip():
        raise ValueError('需要影像来源 / 许可说明 attribution')
    if max_tiles < 1:
        raise ValueError('max_tiles 必须为正数')
    zooms = None if zooms is None else sorted(set(zooms))
    if fit_tile_budget and zooms is not None:
        raise ValueError('fit_tile_budget 需要自动 zoom')
    if zooms == []:
        raise ValueError('至少指定一个 zoom')
    for z in zooms or []:
        xyz_to_tms(z, 0)
    if display_range is not None:
        if (len(display_range) != 2 or not all(math.isfinite(v) for v in display_range)
                or not display_range[0] < display_range[1]):
            raise ValueError('display_range 需要有限的 low < high')
    temporary = None
    try:
        with rasterio.open(source) as src:
            if src.driver != 'GTiff' or src.crs is None:
                raise ValueError('需要带 CRS 的 GeoTIFF')
            expected = (ColorInterp.red, ColorInterp.green, ColorInterp.blue)
            gray = src.colorinterp in ((ColorInterp.gray,), (ColorInterp.gray, ColorInterp.alpha))
            rgb = (src.count in (3, 4) and src.colorinterp[:3] == expected
                   and (src.count == 3 or src.colorinterp[3] == ColorInterp.alpha))
            palette = src.colorinterp == (ColorInterp.palette,)
            uint16 = all(dtype == 'uint16' for dtype in src.dtypes)
            int16 = all(dtype == 'int16' for dtype in src.dtypes)
            floating = len(set(src.dtypes)) == 1 and src.dtypes[0] in ('float32', 'float64')
            scaled = uint16 or int16 or floating
            if scaled:
                if not (gray or rgb):
                    raise ValueError('uint16 / int16 / float32 / float64 仅支持灰度 / RGB 正射影像')
                if display_range is None:
                    raise ValueError('uint16 / int16 / float32 / float64 需要显式 display_range / --display-range LOW HIGH')
                limits = np.finfo(src.dtypes[0]) if floating else np.iinfo(src.dtypes[0])
                if not float(limits.min) <= display_range[0] < display_range[1] <= float(limits.max):
                    raise ValueError('display_range 超出影像数据类型范围')
                if not math.isfinite(display_range[1] - display_range[0]):
                    raise ValueError('display_range 跨度必须有限')
                if (int16 or floating) and src.colorinterp[-1] == ColorInterp.alpha:
                    raise ValueError(f'{src.dtypes[0]} alpha 不支持；请使用 nodata / mask 表示覆盖')
            elif not (gray or rgb or palette) or any(dtype != 'uint8' for dtype in src.dtypes):
                raise ValueError('仅支持 uint8 或显式缩放的 uint16 / int16 / float32 / float64 正射影像')
            elif display_range is not None:
                raise ValueError('display_range 仅用于 uint16 / int16 / float32 / float64 影像')
            colors = None
            if palette:
                # GeoTIFF colour tables provide RGB; nodata/masks supply coverage.
                colors = np.zeros((256, 3), dtype='uint8')
                for index, color in src.colormap(1).items():
                    colors[index] = color[:3]
            has_alpha = src.colorinterp[-1] == ColorInterp.alpha
            if has_alpha and (src.nodata is not None or any(
                    MaskFlags.per_dataset in flags and MaskFlags.alpha not in flags
                    for flags in src.mask_flag_enums)):
                # GDAL's existing-alpha warp can ignore an additional mask/nodata
                # definition. Reject ambiguity instead of publishing opaque holes.
                raise ValueError('alpha 不能同时带 nodata / 独立 mask；请先合并为 alpha')
            # Reject pole/dateline-spanning footprints rather than silently clipping them.
            west, south, east, north = transform_bounds(src.crs, 'EPSG:4326', *src.bounds, densify_pts=41)
            if not (-180 <= west < east <= 180 and -85.05112878 <= south < north <= 85.05112878):
                raise ValueError('影像范围必须在 Web Mercator 覆盖内且不跨日期变更线')
            left, bottom, right, top = transform_bounds(src.crs, 'EPSG:3857', *src.bounds, densify_pts=41)
            limit = WEB_MERCATOR_LIMIT
            automatic = zooms is None
            if automatic:
                transform, _, _ = calculate_default_transform(
                    src.crs, 'EPSG:3857', src.width, src.height, *src.bounds)
                resolution = max(abs(transform.a), abs(transform.e))
                if not math.isfinite(resolution) or resolution <= 0:
                    raise ValueError('无法确定影像像素分辨率；请显式指定 zoom')
                native = max(0, min(30, math.ceil(math.log2((2*limit/256)/resolution))))
                # Overview levels keep map requests bounded when zoomed out.
                zooms = range(native + 1)
            jobs = []
            for z in zooms:
                n, span = 2**z, 2*limit/2**z
                x0, x1 = max(0, math.floor((left+limit)/span)), min(n-1, math.ceil((right+limit)/span)-1)
                y0, y1 = max(0, math.floor((limit-top)/span)), min(n-1, math.ceil((limit-bottom)/span)-1)
                if len(jobs)+(x1-x0+1)*(y1-y0+1) > max_tiles:
                    if automatic and fit_tile_budget and jobs:
                        break
                    raise ValueError('瓦片数量超过上限；请减小 zoom 或裁剪影像')
                jobs.extend((z, x, y) for x in range(x0, x1+1) for y in range(y0, y1+1))
            selected_zoom = jobs[-1][0]
            fd, temporary = tempfile.mkstemp(prefix='.orthophoto-', suffix='.mbtiles', dir=path.parent)
            os.close(fd)
            with MBTiles(temporary) as db:
                db.set_metadata({'name': path.stem, 'attribution': attribution.strip(),
                                 'description': ('Local orthophoto GeoTIFF import' +
                                     (f'; {src.dtypes[0]} display range {display_range[0]} {display_range[1]}'
                                      if scaled else '')),
                                 'bounds': ','.join(map(str, (west, south, east, north)))})
                if automatic:
                    db.set_metadata({'ctrlnet:zoom_selection': 'auto-native',
                                     'ctrlnet:source_resolution_m': resolution})
                    if fit_tile_budget:
                        db.set_metadata({'ctrlnet:zoom_selection': 'auto-budget',
                                         'ctrlnet:native_zoom': native,
                                         'ctrlnet:selected_zoom': selected_zoom,
                                         'ctrlnet:max_tiles': max_tiles})
                for z, x, y in jobs:
                    span = 2*limit/2**z
                    tile_left, tile_top = -limit+x*span, limit-y*span
                    # WarpedVRT disallows boundless reads: a tile-sized destination VRT
                    # supplies transparent pixels outside the source footprint.
                    from rasterio.transform import from_bounds as affine_bounds
                    with WarpedVRT(src, crs='EPSG:3857', transform=affine_bounds(
                            tile_left, tile_top-span, tile_left+span, tile_top, 256, 256),
                            width=256, height=256, add_alpha=not has_alpha,
                            resampling=Resampling.nearest if palette else Resampling.bilinear) as tile_vrt:
                        pixels = tile_vrt.read()
                    if scaled:
                        low, high = display_range
                        # Clip before subtraction to avoid overflow for extreme float samples.
                        radiometry = pixels[:-1].astype('float64')
                        finite = np.isfinite(radiometry).all(axis=0, keepdims=True)
                        radiometry = np.where(np.isfinite(radiometry), radiometry, low)
                        color = np.rint((np.clip(radiometry, low, high)-low)
                                        / (high-low) * 255.0).astype('uint8')
                        # GDAL-generated floating alpha uses 0..255, not finfo.max.
                        alpha_max = 255.0 if floating else np.iinfo(src.dtypes[0]).max
                        alpha = np.rint(np.clip(pixels[-1:].astype('float64')
                                               * (255.0/alpha_max), 0, 255)).astype('uint8')
                        alpha = np.where(finite, alpha, 0).astype('uint8')
                        pixels = np.concatenate((color, alpha), axis=0)
                    if palette:
                        # Do not interpolate category indices into unrelated colours.
                        pixels = np.concatenate((np.moveaxis(colors[pixels[0]], -1, 0),
                                                 pixels[1:2]), axis=0)
                    if gray:
                        pixels = np.stack((pixels[0], pixels[0], pixels[0], pixels[1]))
                    if not pixels[3].any():
                        continue
                    buffer = io.BytesIO()
                    Image.fromarray(np.moveaxis(pixels, 0, -1)).save(buffer, format='PNG')
                    db.put_tile(z, x, y, buffer.getvalue())
                count, first_zoom, last_zoom = db.connection.execute(
                    'SELECT count(*), min(zoom_level), max(zoom_level) FROM tiles'
                ).fetchone()
                if not count:
                    raise ValueError('指定 zoom 未产生可见像素；请提高 zoom')
                db.set_metadata({'minzoom': first_zoom, 'maxzoom': last_zoom})
                if not automatic and first_zoom > zooms[0]:
                    db.set_metadata({'ctrlnet:requested_minzoom': zooms[0]})
            # Atomic no-clobber publication on the same filesystem.
            os.link(temporary, path)
            return count
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
