"""Offline JPEG MBTiles browser check; synthetic imagery, no real-world imagery claim."""
import io
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image
from playwright.sync_api import sync_playwright
from ctrlnet.tiles import MBTiles
from e2e_database import isolated_environment
from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-jpeg-mbtiles'))
out.mkdir(parents=True, exist_ok=True)
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src')
cache = Path(env['CTRLNET_DB']).parent / 'jpeg_test.mbtiles'
buffer = io.BytesIO()
Image.new('RGB', (256, 256), (30, 80, 150)).save(buffer, format='JPEG')
with MBTiles(cache) as db:
    db.set_metadata({'bounds': '-180,-85,180,85', 'minzoom': 0, 'maxzoom': 1,
                     'description': 'Synthetic JPEG regression fixture'})
    for z in (0, 1):
        for x in range(2**z):
            for y in range(2**z):
                db.put_tile(z, x, y, buffer.getvalue())
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app',
                           '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for path, selector in [('/', '#dashboard-basemap'), ('/thesis', '#basemap-select')]:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            responses, errors = [], []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.on('response', lambda response: responses.append(response)
                    if '/tiles/jpeg_test/' in response.url else None)
            page.goto(base + path, wait_until='networkidle')
            page.wait_for_function("document.querySelectorAll('%s option[value=\"mbtiles:jpeg_test\"]').length === 1" % selector)
            page.select_option(selector, 'mbtiles:jpeg_test')
            page.wait_for_function("window.ctrlnetBasemap.id === 'mbtiles:jpeg_test' && window.ctrlnetBasemap.state === 'ready'")
            rendered = page.evaluate("""Array.from(document.querySelectorAll('img.leaflet-tile'))
                .filter(img => img.src.includes('/tiles/jpeg_test/') && img.complete && img.naturalWidth === 256).length""")
            assert rendered > 0
            assert responses and all(r.status == 200 and r.headers['content-type'] == 'image/jpeg' for r in responses)
            assert not errors, errors
            page.screenshot(path=str(out / ('dashboard-jpeg.png' if path == '/' else 'editor-jpeg.png')))
            print(f'{path}: {rendered} synthetic JPEG tiles rendered; HTTP image/jpeg; no page errors')
            page.close()
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
