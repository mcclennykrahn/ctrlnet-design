"""GeoTIFF import browser check; synthetic imagery, no real-world imagery claim."""
import numpy as np
import rasterio
from rasterio.transform import from_bounds
import os
from pathlib import Path
import subprocess
import sys

from playwright.sync_api import sync_playwright
from ctrlnet.cli import main
from ctrlnet.tiles import MBTiles
from e2e_database import isolated_environment
from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-orthophoto-mbtiles'))
out.mkdir(parents=True, exist_ok=True)
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src')
cache = Path(env['CTRLNET_DB']).parent / 'orthophoto_test.mbtiles'
source = cache.with_suffix('.tif')
floating = os.environ.get('CTRLNET_E2E_FLOAT') == '1'
int16 = os.environ.get('CTRLNET_E2E_INT16') == '1'
uint16 = os.environ.get('CTRLNET_E2E_UINT16') == '1'
alpha16 = uint16 and os.environ.get('CTRLNET_E2E_ALPHA') == '1'
palette = os.environ.get('CTRLNET_E2E_PALETTE') == '1'
gray = os.environ.get('CTRLNET_E2E_GRAYSCALE') == '1'
label = 'Synthetic grayscale orthophoto fixture' if gray else 'Synthetic orthophoto fixture'
if uint16:
    label = 'Synthetic uint16 scaled orthophoto fixture'
    if alpha16:
        label = 'Synthetic uint16 alpha orthophoto fixture'
if int16:
    label = 'Synthetic int16 scaled orthophoto fixture'
if floating:
    label = 'Synthetic float32 scaled orthophoto fixture'
if palette:
    label = 'Synthetic palette orthophoto fixture'
color_count = 1 if gray or palette else 3
with rasterio.open(source, 'w', driver='GTiff', width=512, height=512, count=color_count + int(alpha16),
                   dtype='float32' if floating else 'int16' if int16 else 'uint16' if uint16 else 'uint8', crs='EPSG:4326',
                   transform=from_bounds(70, 15, 140, 55, 512, 512)) as dst:
    pixels = np.zeros((1 if gray or palette else 3, 512, 512), dtype='uint8')
    if gray or palette:
        pixels[0] = np.indices((512, 512))[1] % 256
    else:
        pixels[0] = 30
        pixels[1] = 120
        pixels[2] = np.indices((512, 512))[1] % 256
    if uint16:
        pixels = pixels.astype('uint16') * 257
        dst.colorinterp = (((rasterio.enums.ColorInterp.gray,) if gray else
                           (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green, rasterio.enums.ColorInterp.blue)) +
                           ((rasterio.enums.ColorInterp.alpha,) if alpha16 else ()))
        if alpha16:
            alpha = np.full((1, 512, 512), 32896, dtype='uint16')
            alpha[:, :, :256] = 65535
            pixels = np.concatenate((pixels, alpha), axis=0)
    if int16:
        pixels = pixels.astype('int16') * 4 - 512
        dst.colorinterp = ((rasterio.enums.ColorInterp.gray,) if gray else
                           (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green, rasterio.enums.ColorInterp.blue))
    if floating:
        pixels = pixels.astype('float32') / 128.0 - 1
        dst.colorinterp = ((rasterio.enums.ColorInterp.gray,) if gray else
                           (rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green, rasterio.enums.ColorInterp.blue))
    dst.write(pixels)
    if palette:
        dst.write_colormap(1, {i: (i, 255-i, 100, 255) for i in range(256)})
auto_zoom = os.environ.get('CTRLNET_E2E_AUTO_ZOOM') == '1'
zoom_flags = ['--auto-zoom'] if auto_zoom else ['--min-zoom', '4', '--max-zoom', '6']
if os.environ.get('CTRLNET_E2E_ZOOM_BUDGET'):
    assert auto_zoom
    zoom_flags += ['--fit-tile-budget', '--max-tiles', os.environ['CTRLNET_E2E_ZOOM_BUDGET']]
assert main(['tiles', 'import-orthophoto', str(source), str(cache)] + zoom_flags +
            ['--attribution', label + '; test use only'] +
            (['--display-range', '-1', '1'] if floating else
             ['--display-range', '-512', '508'] if int16 else
             ['--display-range', '0', '65535'] if uint16 else [])) == 0
site = cache.with_name('orthophoto_survey.tif')
with rasterio.open(site, 'w', driver='GTiff', width=256, height=256, count=3,
                   dtype='uint8', crs='EPSG:32650',
                   transform=from_bounds(414000, 4417000, 421000, 4424000, 256, 256)) as dst:
    dst.write(np.full((3, 256, 256), 120, dtype='uint8'))
site_cache = site.with_suffix('.mbtiles')
assert main(['tiles', 'import-orthophoto', str(site), str(site_cache),
             '--min-zoom', '2', '--max-zoom', '12', '--attribution', 'Synthetic survey fixture']) == 0
with MBTiles(site_cache, readonly=True) as db:
    site_min_zoom = int(db.metadata['minzoom'])
    site_max_zoom = int(db.metadata['maxzoom'])
    assert site_min_zoom > 2
site_zoom_label = f'z{site_min_zoom}–{site_max_zoom}'
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app',
                           '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for path, selector in [('/', '#dashboard-basemap'), ('/editor', '#basemap-select'), ('/thesis', '#basemap-select')]:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            responses, errors = [], []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.on('response', lambda response: responses.append(response)
                    if '/tiles/orthophoto_test/' in response.url else None)
            page.goto(base + path, wait_until='networkidle')
            page.wait_for_function("document.querySelectorAll('%s option[value=\"mbtiles:orthophoto_test\"]').length === 1" % selector)
            page.select_option(selector, 'mbtiles:orthophoto_test')
            page.wait_for_function("window.ctrlnetBasemap.id === 'mbtiles:orthophoto_test' && window.ctrlnetBasemap.state === 'ready'")
            rendered = page.evaluate("""Array.from(document.querySelectorAll('img.leaflet-tile'))
                .filter(img => img.src.includes('/tiles/orthophoto_test/') && img.complete && img.naturalWidth === 256).length""")
            assert rendered > 0
            assert responses and all(r.status == 200 and r.headers['content-type'] == 'image/png' for r in responses)
            assert any(label in text for text in
                       page.locator('.leaflet-control-attribution').all_inner_texts())
            assert label in page.locator('#dashboard-basemap-licence' if path == '/' else '#basemap-licence').inner_text()
            site_option = page.locator(f'{selector} option[value="mbtiles:orthophoto_survey"]')
            assert site_zoom_label in site_option.inner_text()
            if path == '/thesis':
                assert not page.is_checked('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 0
                page.check('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 1
                page.uncheck('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 0
            page.screenshot(path=str(out / ('dashboard-orthophoto.png' if path == '/' else path.strip('/') + '-orthophoto.png')))
            print(f'{path}: {rendered} synthetic GeoTIFF tiles rendered; HTTP image/png; no page errors')
            if auto_zoom and path == '/':
                page.evaluate('window.ctrlnetXYZ.map.setZoom(2, {animate: false})')
                page.wait_for_function("""Array.from(document.querySelectorAll('#xyz-map img.leaflet-tile'))
                    .some(img => img.src.includes('/tiles/orthophoto_test/2/') && img.complete && img.naturalWidth === 256)""")
                page.wait_for_function("""window.ctrlnetBasemap.id === 'mbtiles:orthophoto_test' &&
                    ['ready', 'partial'].includes(window.ctrlnetBasemap.state)""")
                page.screenshot(path=str(out / 'dashboard-orthophoto-overview.png'))
                print('dashboard: synthetic zoom-2 overview rendered')
            if path == '/':
                page.select_option(selector, 'mbtiles:orthophoto_survey')
                page.wait_for_function("""window.ctrlnetBasemap.id === 'mbtiles:orthophoto_survey' &&
                    ['ready', 'partial'].includes(window.ctrlnetBasemap.state)""")
                page.screenshot(path=str(out / 'dashboard-orthophoto-survey.png'))
                with page.expect_response(lambda response: '/tiles/orthophoto_survey/2/' in response.url) as missing:
                    page.evaluate('window.ctrlnetXYZ.map.setZoom(2, {animate: false})')
                assert missing.value.status == 404
                page.wait_for_function("""window.ctrlnetBasemap.id === 'offline' &&
                    window.ctrlnetBasemap.failure.includes('瓦片未加载')""")
                page.screenshot(path=str(out / 'dashboard-orthophoto-below-coverage.png'))
                print('dashboard: sub-pixel survey overview returned 404 and reported DEM fallback')
            assert not errors, errors
            page.close()
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
