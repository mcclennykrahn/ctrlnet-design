"""Deterministic Chromium partial-timeout UI regression (synthetic tile, no live-load claim)."""
import base64
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-tile-timeout'))
out.mkdir(parents=True, exist_ok=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for path, selector, status in [('/', '#dashboard-basemap', '#dashboard-basemap-status'), ('/thesis', '#basemap-select', '#basemap-status')]:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.goto(base + path, wait_until='networkidle')
            page.wait_for_function('window.CtrlnetBasemaps && window.ctrlnetBasemap')
            page.evaluate('''() => {
              const original = CtrlnetBasemaps.watchTiles;
              CtrlnetBasemaps.watchTiles = (layer, callbacks) => original(layer, callbacks, 500);
            }''')
            served = [False]
            pending = []
            def tile(route):
                if not served[0]:
                    served[0] = True
                    route.fulfill(content_type='image/png', body=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='))
                else:
                    pending.append(route)
                # Remaining requests stay pending until after the assertions.
            page.route('**/server.arcgisonline.com/**', tile)
            page.select_option(selector, 'satellite')
            page.wait_for_function('window.ctrlnetBasemap.state === "partial" && window.ctrlnetBasemap.timedOut === true')
            assert '加载超时' in page.locator(status).inner_text()
            assert page.evaluate('window.ctrlnetBasemap.loaded') == 1
            assert not errors, errors
            page.screenshot(path=str(out / ('dashboard-timeout.png' if path == '/' else 'editor-timeout.png')))
            print(path, page.locator(status).inner_text())
            for route in pending:
                route.abort()
            page.unroute_all(behavior='ignoreErrors')
            page.close()
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
