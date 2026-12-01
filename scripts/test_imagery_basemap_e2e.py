"""Chromium evidence: real imagery basemap selectable beside DEM on dashboard and editor.

Requires network access to server.arcgisonline.com / tile.openstreetmap.org for the
live part; the offline-fallback part blocks those hosts with page.route and needs none.
Usage: VISUAL_ARTIFACTS=/path python scripts/test_imagery_basemap_e2e.py
"""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-imagery-basemap'))
out.mkdir(parents=True, exist_ok=True)
CHROME = os.environ.get('CTRLNET_CHROME', '/opt/ungoogled-chromium/chrome')
ONLINE = os.environ.get('CTRLNET_E2E_OFFLINE_ONLY') != '1'
port = _free_port()
base = f'http://127.0.0.1:{port}'
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port),
                           '--log-level', 'error'], env=env)
READY = "window.ctrlnetBasemap && window.ctrlnetBasemap.id === %r && ['ready','partial'].includes(window.ctrlnetBasemap.state)"
FELL_BACK = "window.ctrlnetBasemap && window.ctrlnetBasemap.id !== %r && !!window.ctrlnetBasemap.failure"
results = []


def rendered_tiles(page, container, host):
    return page.evaluate(
        """([sel, host]) => Array.from(document.querySelectorAll(sel + ' img.leaflet-tile'))
             .filter(img => img.src.includes(host) && img.complete && img.naturalWidth > 0).length""",
        [container, host])


try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=CHROME, args=['--no-sandbox'])
        ctx = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = ctx.new_page()
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        # ---------------- dashboard ----------------
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        assert page.locator('#basemap-quick button[data-basemap="satellite"]').is_visible()
        if ONLINE:
            page.click('#basemap-quick button[data-basemap="satellite"]')
            page.wait_for_function(READY % 'satellite', timeout=30000)
            page.wait_for_timeout(1500)
            n = rendered_tiles(page, '#xyz-map', 'arcgisonline.com')
            assert n > 0, 'no Esri imagery tile rendered'
            attribution = page.locator('#xyz-map .leaflet-control-attribution').inner_text()
            assert 'Esri' in attribution and 'Vantor' in attribution, attribution
            assert 'Esri' in page.locator('#dashboard-basemap-licence').inner_text()
            assert page.locator('#dem-overlay-row').is_visible()
            page.screenshot(path=str(out / 'dashboard-imagery.png'))
            results.append(f'dashboard imagery: {n} Esri tiles rendered; status="{page.locator("#dashboard-basemap-status").inner_text()[:80]}"')
            page.fill('#dem-overlay-opacity', '60')
            page.dispatch_event('#dem-overlay-opacity', 'input')
            op = page.evaluate("window.ctrlnetXYZ.layers.hillshade.options.opacity")
            assert abs(op - 0.6) < 1e-9, op
            page.screenshot(path=str(out / 'dashboard-imagery-dem60.png'))
            page.reload(wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady')
            page.wait_for_function(READY % 'satellite', timeout=30000)
            assert page.input_value('#dashboard-basemap') == 'satellite'
            assert page.input_value('#dem-overlay-opacity') == '60'
            results.append('dashboard: imagery choice + DEM opacity restored after reload (per-project localStorage)')
            page.click('#basemap-quick button[data-basemap="road"]')
            page.wait_for_function(READY % 'road', timeout=30000)
            page.wait_for_timeout(1000)
            n = rendered_tiles(page, '#xyz-map', 'tile.openstreetmap.org')
            assert n > 0
            page.screenshot(path=str(out / 'dashboard-osm.png'))
            results.append(f'dashboard OSM: {n} tiles rendered')
            page.click('#basemap-quick button[data-basemap="offline"]')
            page.wait_for_function(READY % 'offline')
            page.screenshot(path=str(out / 'dashboard-dem.png'))
        # offline fallback: block the imagery host entirely
        off = browser.new_context(viewport={'width': 1440, 'height': 900}).new_page()
        off.on('pageerror', lambda err: errors.append(str(err)))
        off.route('**/server.arcgisonline.com/**', lambda route: route.abort('internetdisconnected'))
        off.goto(base + '/', wait_until='networkidle')
        off.wait_for_function('window.ctrlnetReady')
        off.click('#basemap-quick button[data-basemap="satellite"]')
        off.wait_for_function(FELL_BACK % 'satellite', timeout=30000)
        status = off.locator('#dashboard-basemap-status').inner_text()
        assert '已回退' in status and '已加载' not in status.split('已回退')[0], status
        off.screenshot(path=str(out / 'dashboard-imagery-offline-fallback.png'))
        results.append(f'dashboard offline fallback -> {off.evaluate("window.ctrlnetBasemap.id")}: "{status[:90]}"')
        off.close()
        # ---------------- editor (/thesis) ----------------
        page.goto(base + '/thesis', wait_until='networkidle')
        page.wait_for_function("document.querySelectorAll('#basemap-select option').length >= 3")
        assert page.locator('#basemap-select option[value="satellite"]').count() == 1
        if ONLINE:
            page.select_option('#basemap-select', 'satellite')
            page.wait_for_function(READY % 'satellite', timeout=30000)
            page.wait_for_timeout(1500)
            n = rendered_tiles(page, '#map', 'arcgisonline.com')
            assert n > 0
            assert 'Esri' in page.locator('#map .leaflet-control-attribution').inner_text()
            page.locator('.map-card').screenshot(path=str(out / 'editor-imagery.png'))
            results.append(f'editor imagery: {n} Esri tiles rendered')
            page.check('#basemap-dem-overlay')
            page.wait_for_timeout(500)
            overlay = page.evaluate("""Array.from(document.querySelectorAll('#map img.leaflet-image-layer'))
                .filter(img => img.src.includes('/api/thesis/basemap.png')).map(img => Number(getComputedStyle(img).opacity))""")
            assert overlay == [0.35], overlay  # translucent DEM hillshade above the imagery
            page.locator('.map-card').screenshot(path=str(out / 'editor-imagery-dem-overlay.png'))
            page.reload(wait_until='networkidle')
            page.wait_for_function(READY % 'satellite', timeout=30000)
            assert page.is_checked('#basemap-dem-overlay')
            results.append('editor: imagery choice + DEM overlay restored after reload')
        off = browser.new_context(viewport={'width': 1440, 'height': 900}).new_page()
        off.on('pageerror', lambda err: errors.append(str(err)))
        off.route('**/server.arcgisonline.com/**', lambda route: route.abort('internetdisconnected'))
        off.goto(base + '/thesis', wait_until='networkidle')
        off.wait_for_function("document.querySelectorAll('#basemap-select option').length >= 3")
        off.select_option('#basemap-select', 'satellite')
        off.wait_for_function(FELL_BACK % 'satellite', timeout=30000)
        status = off.locator('#basemap-status').inner_text()
        assert '已回退' in status, status
        off.locator('.map-card').screenshot(path=str(out / 'editor-imagery-offline-fallback.png'))
        results.append(f'editor offline fallback -> {off.evaluate("window.ctrlnetBasemap.id")}: "{status[:90]}"')
        assert not errors, errors
        browser.close()
    print('PASS imagery basemap e2e (no page errors)')
    for line in results:
        print(' -', line)
    print('screenshots:', out)
finally:
    server.terminate()
    server.wait()
