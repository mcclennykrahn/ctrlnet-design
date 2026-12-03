"""Synthetic georeferenced imagery; no external imagery/accuracy claims."""
import io
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds
from PIL import Image
from ctrlnet.tiles import MBTiles, orthophoto_to_mbtiles, WEB_MERCATOR_LIMIT
from ctrlnet.cli import main


def raster(path, *, crs='EPSG:3857', count=3, dtype='uint8', alpha=False):
    limit = WEB_MERCATOR_LIMIT
    data = np.zeros((count, 256, 256), dtype=dtype)
    data[0] = 200
    data[1] = 70
    data[2] = 20
    if count == 4:
        data[3, :, 128:] = 255
    with rasterio.open(path, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype=dtype, crs=crs,
                       transform=from_bounds(0, 0, limit, limit, 256, 256)) as dst:
        dst.write(data)


def test_exact_tile_georeferencing_and_cli(tmp_path, capsys):
    src, out = tmp_path/'ortho.tif', tmp_path/'ortho.mbtiles'
    raster(src)
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '1',
                 '--max-zoom', '1', '--attribution', 'Synthetic fixture, test use']) == 0
    with MBTiles(out, readonly=True) as db:
        assert db.metadata['attribution'] == 'Synthetic fixture, test use'
        assert db.metadata['name'] == 'ortho'
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        np.testing.assert_array_equal(tile[128, 128], [200, 70, 20, 255])
        assert db.get_tile(1, 0, 1) is None
        assert db.connection.execute('SELECT count(*) FROM tiles').fetchone()[0] == 1
    before = out.read_bytes()
    with pytest.raises(ValueError, match='已存在'):
        orthophoto_to_mbtiles(src, out, [1], attribution='test')
    assert out.read_bytes() == before


def test_alpha_partial_coverage(tmp_path):
    src, out = tmp_path/'alpha.tif', tmp_path/'alpha.mbtiles'
    raster(src, count=4)
    orthophoto_to_mbtiles(src, out, [0, 1], attribution='test')
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        assert tile[128, 64, 3] == 0
        assert tile[128, 192, 3] == 255
        world = np.array(Image.open(io.BytesIO(db.get_tile(0, 0, 0))))
        assert world[192, 64, 3] == 0
        assert world[64, 224, 3] == 255


def test_geographic_reprojection_and_mask(tmp_path):
    src, out = tmp_path/'geo.tif', tmp_path/'geo.mbtiles'
    with rasterio.open(src, 'w', driver='GTiff', width=32, height=32, count=3,
                       dtype='uint8', crs='EPSG:4326', nodata=0,
                       transform=from_bounds(10, 10, 20, 20, 32, 32)) as dst:
        data = np.full((3, 32, 32), 170, dtype='uint8')
        data[:, :16] = 0
        dst.write(data)
    orthophoto_to_mbtiles(src, out, [4], attribution='synthetic')
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(4, 8, 7))))
        # Independent lon/lat -> XYZ pixel calculation.
        def pixel(lon, lat):
            x = (lon+180)/360*16
            y = (1-np.arcsinh(np.tan(np.radians(lat)))/np.pi)/2*16
            return tile[int((y-7)*256), int((x-8)*256)]
        assert pixel(15, 12)[3] == 255
        assert pixel(15, 18)[3] == 0
        assert pixel(5, 12)[3] == 0


@pytest.mark.parametrize('case', ['limit', 'empty', 'attribution', 'crs', 'dtype'])
def test_invalid_import_leaves_no_output(tmp_path, case):
    src, out = tmp_path/'src.tif', tmp_path/'out.mbtiles'
    raster(src, crs=None if case == 'crs' else 'EPSG:3857',
           dtype='uint16' if case == 'dtype' else 'uint8')
    with pytest.raises(ValueError):
        orthophoto_to_mbtiles(src, out, [] if case == 'empty' else [1, 2],
            attribution='' if case == 'attribution' else 'test',
            max_tiles=1 if case == 'limit' else 100)
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


def test_mask_and_atomic_failure(tmp_path, monkeypatch):
    src, out = tmp_path/'mask.tif', tmp_path/'mask.mbtiles'
    raster(src)
    with rasterio.open(src, 'r+') as dst:
        mask = np.full((256, 256), 255, dtype='uint8')
        mask[:, :128] = 0
        dst.write_mask(mask)
    orthophoto_to_mbtiles(src, out, [1], attribution='test')
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        assert tile[128, 64, 3] == 0
        assert tile[128, 192, 3] == 255
    out.unlink()
    def fail(*args, **kwargs):
        raise OSError('simulated write failure')
    monkeypatch.setattr(MBTiles, 'put_tile', fail)
    with pytest.raises(OSError, match='simulated'):
        orthophoto_to_mbtiles(src, out, [1], attribution='test')
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


@pytest.mark.parametrize('mode', ['plain', 'alpha', 'nodata', 'mask'])
def test_grayscale_intensity_and_transparency(tmp_path, mode):
    """Exact tile alignment separates intensity from coverage, including valid black."""
    from rasterio.enums import ColorInterp
    src, out = tmp_path/'gray.tif', tmp_path/'gray.mbtiles'
    count = 2 if mode == 'alpha' else 1
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype='uint8', crs='EPSG:3857',
                       nodata=0 if mode == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT,
                                             WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        data = np.full((count, 256, 256), 137, dtype='uint8')
        data[0, :, :128] = 0
        if mode == 'alpha':
            data[1, :, :128] = 0
            data[1, :, 128:] = 96
            dst.colorinterp = (ColorInterp.gray, ColorInterp.alpha)
        dst.write(data)
        if mode == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:, :128] = 0
            dst.write_mask(mask)
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '1',
                 '--max-zoom', '1', '--attribution', 'Synthetic grayscale test']) == 0
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        np.testing.assert_array_equal(tile[128, 192], [137, 137, 137, 96 if mode == 'alpha' else 255])
        assert tile[128, 64, 3] == (255 if mode == 'plain' else 0)
        if mode == 'plain':
            np.testing.assert_array_equal(tile[128, 64, :3], [0, 0, 0])


@pytest.mark.parametrize('coverage', ['plain', 'nodata', 'mask'])
def test_palette_colors_and_coverage(tmp_path, coverage):
    src, out = tmp_path/'palette.tif', tmp_path/'palette.mbtiles'
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=1, dtype='uint8', crs='EPSG:3857',
                       nodata=0 if coverage == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT,
                                             WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        indices = np.zeros((1, 256, 256), dtype='uint8')
        indices[:, :, 128:] = 7
        dst.write(indices)
        dst.write_colormap(1, {0: (0, 0, 0, 255), 7: (23, 179, 91, 255)})
        if coverage == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:, :128] = 0
            dst.write_mask(mask)
    orthophoto_to_mbtiles(src, out, [0, 1], attribution='Synthetic palette fixture')
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        np.testing.assert_array_equal(tile[128, 192], [23, 179, 91, 255])
        assert tile[128, 64, 3] == (255 if coverage == 'plain' else 0)
        if coverage == 'plain':
            np.testing.assert_array_equal(tile[128, 64], [0, 0, 0, 255])
        world = np.array(Image.open(io.BytesIO(db.get_tile(0, 0, 0))))
        assert world[192, 64, 3] == 0
        np.testing.assert_array_equal(world[64, 224], [23, 179, 91, 255])
        assert set(map(tuple, world[world[:, :, 3] > 0, :3])) <= {(0, 0, 0), (23, 179, 91)}


@pytest.mark.parametrize('count', [1, 3])
@pytest.mark.parametrize('coverage', ['plain', 'nodata', 'mask'])
def test_uint16_explicit_display_range(tmp_path, count, coverage):
    src, out = tmp_path/'sixteen.tif', tmp_path/'sixteen.mbtiles'
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype='uint16', crs='EPSG:3857',
                       nodata=0 if coverage == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        if count == 3:
            dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green, rasterio.enums.ColorInterp.blue)
        data = np.full((count, 256, 256), 3000, dtype='uint16')
        data[:, :, :64] = 0
        data[:, :, 192:] = 65535
        dst.write(data)
        if coverage == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:, :64] = 0
            dst.write_mask(mask)
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '1',
                 '--max-zoom', '1', '--attribution', 'Synthetic uint16 fixture',
                 '--display-range', '1000', '5000']) == 0
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        np.testing.assert_array_equal(tile[128, 128], [128, 128, 128, 255])
        np.testing.assert_array_equal(tile[128, 224], [255, 255, 255, 255])
        assert tile[128, 32, 3] == (255 if coverage == 'plain' else 0)
        assert tile[128, 32, 0] == 0
        assert 'uint16 display range 1000.0 5000.0' in db.metadata['description']


@pytest.mark.parametrize('limits', [None, (1, 1), (5, 1), (-1, 1), (0, 65536), (0, float('nan')), (0, float('inf'))])
def test_uint16_rejects_missing_invalid_range(tmp_path, limits):
    src, out = tmp_path/'sixteen.tif', tmp_path/'sixteen.mbtiles'
    raster(src, dtype='uint16')
    with pytest.raises(ValueError):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=limits)
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


def test_uint8_rejects_display_range(tmp_path):
    src, out = tmp_path/'eight.tif', tmp_path/'eight.mbtiles'
    raster(src)
    with pytest.raises(ValueError, match='uint16'):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=(0, 255))
    assert not out.exists()


@pytest.mark.parametrize('dtype', ['uint8', 'uint16'])
@pytest.mark.parametrize('count', [2, 4])
@pytest.mark.parametrize('coverage', ['alpha', 'mask', 'nodata'])
def test_alpha_independent_of_display_range(tmp_path, count, coverage, dtype):
    """Reject ambiguous coverage for either depth; preserve plain alpha exactly."""
    from rasterio.enums import ColorInterp
    src, out = tmp_path/'alpha.tif', tmp_path/'alpha.mbtiles'
    sixteen = dtype == 'uint16'
    limits = (1000, 5000) if sixteen else None
    intensity = 3000 if sixteen else 128
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype=dtype, crs='EPSG:3857',
                       nodata=0 if coverage == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT,
                                             WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        dst.colorinterp = ((ColorInterp.gray, ColorInterp.alpha) if count == 2 else
                           (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha))
        data = np.full((count, 256, 256), intensity, dtype=dtype)
        # Transparent, quarter, half and opaque coverage, all at the same intensity.
        for i, opacity in enumerate(([0, 16448, 32896, 65535] if sixteen else [0, 64, 128, 255])):
            data[-1, :, i*64:(i+1)*64] = opacity
        if coverage == 'nodata':
            data[:-1, :64] = 0
        dst.write(data)
        if coverage == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:64] = 0
            dst.write_mask(mask)
    before = src.read_bytes()
    if coverage != 'alpha':
        with pytest.raises(ValueError, match='合并为 alpha'):
            orthophoto_to_mbtiles(src, out, [0, 1], attribution='synthetic',
                                  display_range=limits)
        assert not out.exists()
        assert not list(tmp_path.glob('.orthophoto-*'))
        assert src.read_bytes() == before
        return
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '0',
                 '--max-zoom', '1', '--attribution', 'Synthetic alpha fixture'] +
                (['--display-range', '1000', '5000'] if sixteen else [])) == 0
    assert src.read_bytes() == before
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        for x, alpha in [(32, 0), (96, 64), (160, 128), (224, 255)]:
            assert tile[128, x, 3] == alpha
            if alpha:
                np.testing.assert_array_equal(tile[128, x, :3], [128, 128, 128])
        world = np.array(Image.open(io.BytesIO(db.get_tile(0, 0, 0))))
        assert world[192, 64, 3] == 0  # Outside the orthophoto footprint.
        assert world[64, 208, 3] == 128


def test_uint16_alpha_empty_and_missing_range_leave_no_cache(tmp_path):
    from rasterio.enums import ColorInterp
    src, out = tmp_path/'empty16.tif', tmp_path/'empty16.mbtiles'
    with rasterio.open(src, 'w', driver='GTiff', width=32, height=32,
                       count=2, dtype='uint16', crs='EPSG:3857',
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT,
                                             WEB_MERCATOR_LIMIT, 32, 32)) as dst:
        dst.colorinterp = (ColorInterp.gray, ColorInterp.alpha)
        dst.write(np.zeros((2, 32, 32), dtype='uint16'))
    for limits, message in [(None, 'display_range'), ((1000, 5000), '可见像素')]:
        with pytest.raises(ValueError, match=message):
            orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=limits)
        assert not out.exists()
        assert not list(tmp_path.glob('.orthophoto-*'))


@pytest.mark.parametrize('crs', ['EPSG:3857', 'EPSG:4326'])
def test_auto_zoom_native_resolution_and_cli(tmp_path, crs):
    src, out = tmp_path/'native.tif', tmp_path/'native.mbtiles'
    bounds = (0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT) if crs.endswith('3857') else (0, 0, 10, 10)
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=3, dtype='uint8', crs=crs,
                       transform=from_bounds(*bounds, 256, 256)) as dst:
        dst.write(np.full((3, 256, 256), 170, dtype='uint8'))
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--auto-zoom',
                 '--attribution', 'Synthetic test only']) == 0
    with MBTiles(out, readonly=True) as db:
        meta = db.metadata
        assert meta['ctrlnet:zoom_selection'] == 'auto-native'
        z = int(meta['maxzoom'])
        assert meta['minzoom'] == '0'
        assert z == (1 if crs.endswith('3857') else 6)
        resolution = float(meta['ctrlnet:source_resolution_m'])
        assert WEB_MERCATOR_LIMIT*2/(256*2**z) <= resolution
        assert db.connection.execute('SELECT DISTINCT zoom_level FROM tiles ORDER BY zoom_level').fetchall() == [
            (level,) for level in range(z + 1)
        ]


@pytest.mark.parametrize('flags', [[], ['--min-zoom', '1'], ['--auto-zoom', '--min-zoom', '1'],
                                   ['--auto-zoom', '--max-zoom', '1']])
def test_auto_zoom_cli_rejects_ambiguous_selection(tmp_path, flags):
    out = tmp_path/'invalid.mbtiles'
    assert main(['tiles', 'import-orthophoto', str(tmp_path/'unused.tif'), str(out),
                 '--attribution', 'test'] + flags) == 2
    assert not out.exists()


def test_auto_zoom_cap_does_not_silently_reduce_resolution(tmp_path):
    src, out = tmp_path/'native.tif', tmp_path/'native.mbtiles'
    # The four native tiles fit this cap by themselves, but the overviews add two.
    with rasterio.open(src, 'w', driver='GTiff', width=512, height=512, count=3,
                       dtype='uint8', crs='EPSG:3857',
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT, 512, 512)) as dst:
        dst.write(np.full((3, 512, 512), 100, dtype='uint8'))
    with pytest.raises(ValueError, match='超过上限'):
        orthophoto_to_mbtiles(src, out, attribution='test', max_tiles=4)
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


@pytest.mark.parametrize('zooms', [None, range(2, 19)])
def test_zoom_metadata_excludes_empty_overviews(tmp_path, zooms):
    src, out = tmp_path/'survey.tif', tmp_path/'survey.mbtiles'
    bounds = (1_000_000, 1_000_000, 1_000_256, 1_000_256)
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256, count=3,
                       dtype='uint8', crs='EPSG:3857',
                       transform=from_bounds(*bounds, 256, 256)) as dst:
        dst.write(np.full((3, 256, 256), 100, dtype='uint8'))
    orthophoto_to_mbtiles(src, out, zooms, attribution='Synthetic test only')
    with MBTiles(out, readonly=True) as db:
        levels = [row[0] for row in db.connection.execute(
            'SELECT DISTINCT zoom_level FROM tiles ORDER BY zoom_level'
        )]
        assert 0 < levels[0] < levels[-1] == 18
        assert db.metadata['minzoom'] == str(levels[0])
        assert db.metadata['maxzoom'] == str(levels[-1])
        assert db.get_tile(2, 2, 1) is None
        assert db.metadata.get('ctrlnet:requested_minzoom') == (None if zooms is None else '2')


@pytest.mark.parametrize('budget,expected', [(1, 0), (2, 1), (4, 1), (6, 2), (100, 2)])
def test_budget_fit_pyramid_is_opt_in_and_disclosed(tmp_path, capsys, budget, expected):
    import json
    src, out = tmp_path/'budget.tif', tmp_path/'budget.mbtiles'
    with rasterio.open(src, 'w', driver='GTiff', width=512, height=512, count=3,
                       dtype='uint8', crs='EPSG:3857',
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT, 512, 512)) as dst:
        dst.write(np.full((3, 512, 512), 100, dtype='uint8'))
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--auto-zoom',
                 '--fit-tile-budget', '--max-tiles', str(budget), '--attribution', 'Synthetic']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['native_zoom'] == 2
    assert result['selected_zoom'] == expected
    assert result['resolution_reduced'] == (expected < 2)
    assert result['minzoom'] == 0 and result['maxzoom'] == expected
    with MBTiles(out, readonly=True) as db:
        assert db.metadata['ctrlnet:zoom_selection'] == 'auto-budget'
        assert db.metadata['ctrlnet:max_tiles'] == str(budget)
        levels = db.connection.execute('SELECT zoom_level, count(*) FROM tiles GROUP BY zoom_level').fetchall()
        assert levels == [(z, 1 if z == 0 else 4**(z-1)) for z in range(expected+1)]
        assert sum(n for _, n in levels) <= budget
        pixel = Image.open(io.BytesIO(db.get_tile(expected, 2**expected-1, 0))).convert('RGBA')
        assert pixel.getpixel((192, 64) if expected == 0 else (128, 128)) == (100, 100, 100, 255)
    assert not list(tmp_path.glob('.orthophoto-*'))


def test_budget_fit_rejects_explicit_zoom(tmp_path):
    with pytest.raises(ValueError, match='自动 zoom'):
        # Use a real source to exercise selection validation before raster decoding.
        src = tmp_path/'source.tif'
        src.touch()
        orthophoto_to_mbtiles(src, tmp_path/'out.mbtiles', [0], attribution='test', fit_tile_budget=True)
    assert main(['tiles', 'import-orthophoto', str(src), str(tmp_path/'cli.mbtiles'),
                 '--min-zoom', '0', '--max-zoom', '1', '--fit-tile-budget', '--attribution', 'test']) == 2
    assert not list(tmp_path.glob('*.mbtiles'))


@pytest.mark.parametrize('count', [1, 3])
@pytest.mark.parametrize('coverage', ['none', 'nodata', 'mask'])
def test_int16_signed_display_range(tmp_path, count, coverage):
    src, out = tmp_path/'signed.tif', tmp_path/'signed.mbtiles'
    data = np.full((count, 256, 256), -1000, dtype='int16')
    data[:, :, 64:128] = 0
    data[:, :, 128:192] = 1000
    data[:, :, 192:] = 2000
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype='int16', crs='EPSG:3857',
                       nodata=-32768 if coverage == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        if count == 3:
            dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                               rasterio.enums.ColorInterp.blue)
        if coverage == 'nodata':
            data[:, :32] = -32768
        dst.write(data)
        if coverage == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:32] = 0
            dst.write_mask(mask)
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '0',
                 '--max-zoom', '1', '--display-range', '-1000', '1000',
                 '--attribution', 'Synthetic signed fixture']) == 0
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        for x, expected in [(32, 0), (96, 128), (160, 255), (224, 255)]:
            np.testing.assert_array_equal(tile[128, x], [expected]*3 + [255])
        assert tile[16, 96, 3] == (255 if coverage == 'none' else 0)
        world = np.array(Image.open(io.BytesIO(db.get_tile(0, 0, 0))))
        assert world[192, 64, 3] == 0
        assert world[64, 224, 3] == 255
        assert 'int16 display range -1000.0 1000.0' in db.metadata['description']


@pytest.mark.parametrize('limits', [None, (-32769, 1), (0, 32768), (1, 1),
                                   (0, float('nan')), (float('-inf'), 1)])
def test_int16_invalid_range_atomic(tmp_path, limits):
    src, out = tmp_path/'signed.tif', tmp_path/'signed.mbtiles'
    raster(src, dtype='int16')
    with pytest.raises(ValueError):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=limits)
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


def test_int16_alpha_rejected(tmp_path):
    src, out = tmp_path/'signed.tif', tmp_path/'signed.mbtiles'
    raster(src, count=4, dtype='int16')
    with rasterio.open(src, 'r+') as dst:
        dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                           rasterio.enums.ColorInterp.blue, rasterio.enums.ColorInterp.alpha)
    with pytest.raises(ValueError, match='int16 alpha'):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=(-1000, 1000))
    assert not out.exists()


@pytest.mark.parametrize('dtype', ['float32', 'float64'])
@pytest.mark.parametrize('count', [1, 3])
@pytest.mark.parametrize('coverage', ['none', 'nodata', 'mask'])
def test_float_display_range(tmp_path, count, coverage, dtype):
    src, out = tmp_path/'signed.tif', tmp_path/'signed.mbtiles'
    data = np.full((count, 256, 256), -1000, dtype=dtype)
    data[:, :, 64:128] = 0
    data[:, :, 128:192] = 1000
    data[:, :, 192:] = 2000
    with rasterio.open(src, 'w', driver='GTiff', width=256, height=256,
                       count=count, dtype=dtype, crs='EPSG:3857',
                       nodata=-32768 if coverage == 'nodata' else None,
                       transform=from_bounds(0, 0, WEB_MERCATOR_LIMIT, WEB_MERCATOR_LIMIT, 256, 256)) as dst:
        if count == 3:
            dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                               rasterio.enums.ColorInterp.blue)
        if coverage == 'nodata':
            data[:, :32] = -32768
        dst.write(data)
        if coverage == 'mask':
            mask = np.full((256, 256), 255, dtype='uint8')
            mask[:32] = 0
            dst.write_mask(mask)
    assert main(['tiles', 'import-orthophoto', str(src), str(out), '--min-zoom', '0',
                 '--max-zoom', '1', '--display-range', '-1000', '1000',
                 '--attribution', 'Synthetic signed fixture']) == 0
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        for x, expected in [(32, 0), (96, 128), (160, 255), (224, 255)]:
            np.testing.assert_array_equal(tile[128, x], [expected]*3 + [255])
        assert tile[16, 96, 3] == (255 if coverage == 'none' else 0)
        world = np.array(Image.open(io.BytesIO(db.get_tile(0, 0, 0))))
        assert world[192, 64, 3] == 0
        assert world[64, 224, 3] == 255
        assert f'{dtype} display range -1000.0 1000.0' in db.metadata['description']




@pytest.mark.parametrize('dtype', ['float32', 'float64'])
@pytest.mark.parametrize('invalid', [float('nan'), float('inf'), float('-inf')])
def test_float_nonfinite_is_transparent(tmp_path, dtype, invalid):
    src, out = tmp_path/'float.tif', tmp_path/'float.mbtiles'
    raster(src, dtype=dtype)
    with rasterio.open(src, 'r+') as dst:
        dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                           rasterio.enums.ColorInterp.blue)
        data = np.full((3, 256, 256), 0.5, dtype=dtype)
        data[1, :, :64] = invalid
        data[:, :, 192:] = np.finfo(dtype).max
        dst.write(data)
    orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=(0, 1))
    with MBTiles(out, readonly=True) as db:
        tile = np.array(Image.open(io.BytesIO(db.get_tile(1, 1, 0))))
        assert tile[128, 32, 3] == 0
        np.testing.assert_array_equal(tile[128, 128], [128, 128, 128, 255])
        np.testing.assert_array_equal(tile[128, 224], [255, 255, 255, 255])


@pytest.mark.parametrize('dtype', ['float32', 'float64'])
@pytest.mark.parametrize('limits', [None, (1, 1), (0, float('inf')), (float('nan'), 1),
                                   (-1e309, 1), (-1e308, 1e308)])
def test_float_invalid_range_atomic(tmp_path, dtype, limits):
    src, out = tmp_path/'float.tif', tmp_path/'float.mbtiles'
    raster(src, dtype=dtype)
    with pytest.raises(ValueError):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=limits)
    assert not out.exists()
    assert not list(tmp_path.glob('.orthophoto-*'))


@pytest.mark.parametrize('dtype', ['float32', 'float64'])
def test_float_alpha_rejected(tmp_path, dtype):
    src, out = tmp_path/'float.tif', tmp_path/'float.mbtiles'
    raster(src, count=4, dtype=dtype)
    with rasterio.open(src, 'r+') as dst:
        dst.colorinterp = (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green,
                           rasterio.enums.ColorInterp.blue, rasterio.enums.ColorInterp.alpha)
    with pytest.raises(ValueError, match=f'{dtype} alpha'):
        orthophoto_to_mbtiles(src, out, [1], attribution='synthetic', display_range=(0, 1))
    assert not out.exists()
