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
uint16 = os.environ.get('CTRLNET_E2E_UINT16') == '1'
alpha16 = uint16 and os.environ.get('CTRLNET_E2E_ALPHA') == '1'
palette = os.environ.get('CTRLNET_E2E_PALETTE') == '1'
gray = os.environ.get('CTRLNET_E2E_GRAYSCALE') == '1'
label = 'Synthetic grayscale orthophoto fixture' if gray else 'Synthetic orthophoto fixture'
if uint16:
    label = 'Synthetic uint16 scaled orthophoto fixture'
    if alpha16:
        label = 'Synthetic uint16 alpha orthophoto fixture'
if palette:
    label = 'Synthetic palette orthophoto fixture'
color_count = 1 if gray or palette else 3
with rasterio.open(source, 'w', driver='GTiff', width=512, height=512, count=color_count + int(alpha16),
                   dtype='uint16' if uint16 else 'uint8', crs='EPSG:4326',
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
    dst.write(pixels)
    if palette:
        dst.write_colormap(1, {i: (i, 255-i, 100, 255) for i in range(256)})
assert main(['tiles', 'import-orthophoto', str(source), str(cache), '--min-zoom', '4',
             '--max-zoom', '6', '--attribution', label + '; test use only'] +
            (['--display-range', '0', '65535'] if uint16 else [])) == 0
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
            if path == '/thesis':
                assert not page.is_checked('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 0
                page.check('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 1
                page.uncheck('#basemap-dem-overlay')
                assert page.locator('#map img.leaflet-image-layer').count() == 0
            assert not errors, errors
            page.screenshot(path=str(out / ('dashboard-orthophoto.png' if path == '/' else path.strip('/') + '-orthophoto.png')))
            print(f'{path}: {rendered} synthetic GeoTIFF tiles rendered; HTTP image/png; no page errors')
            page.close()
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
