"""Chromium terrain-notice evidence at desktop, tablet and phone widths."""
import os
from pathlib import Path
import subprocess
import sys
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

out = Path(os.environ['VISUAL_ARTIFACTS']) / os.environ.get('VISUAL_PHASE', 'after')
out.mkdir(parents=True, exist_ok=True)
port = str(_free_port())
base = 'http://127.0.0.1:' + port
proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', port, '--log-level', 'error'], env=isolated_environment())
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for width in (1440, 1100, 820, 390, 320):
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            if os.environ.get('VISUAL_PHASE') == 'before':
                for filename in ('style.css', 'index.html'):
                    original = subprocess.check_output(['git', 'show', 'HEAD:src/ctrlnet/webmap/static/' + filename]).decode()
                    pattern = '**/static/style.css' if filename == 'style.css' else base + '/'
                    page.route(pattern, lambda route, request, body=original, f=filename: route.fulfill(body=body, content_type='text/css' if f.endswith('css') else 'text/html'))
            page.goto(base)
            page.wait_for_function('window.ctrlnetReady')
            page.wait_for_function('window.ctrlnetTerrainView && document.querySelector("#terrain-status").getAttribute("aria-busy") === "false"')
            page.wait_for_timeout(400)
            notice = page.locator('#terrain-status')
            notice.evaluate("e => e.textContent = ''")
            assert not notice.is_visible()
            notice.evaluate("e => e.textContent = '地形数据已载入 · EPSG:32650 · 当前视窗 DEM / terrain_sample_123456789012345678901234567890.tif'")
            notice.scroll_into_view_if_needed()
            notice.screenshot(path=out / f'{width}-notice.png')
            page.screenshot(path=out / f'{width}-context.png')
            assert notice.is_visible()
            if os.environ.get('VISUAL_PHASE') != 'before':
                if width > 1024:
                    box = notice.bounding_box()
                    canvas = page.locator('.map-stage').bounding_box()
                    assert box['x'] >= canvas['x'] and box['x'] + box['width'] <= canvas['x'] + canvas['width']
                assert notice.evaluate('e => e.scrollWidth <= e.clientWidth')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            notice.evaluate("e => e.textContent = ''")
            assert not notice.is_visible()
            page.close()
        browser.close()
    print('PASS: five widths, synthetic terrain notice containment and empty-state hiding')
finally:
    proc.terminate()
    proc.wait(timeout=10)
