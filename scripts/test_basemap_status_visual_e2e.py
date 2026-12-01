"""Chromium evidence for the dashboard coordinate-system status panel."""
import os
import subprocess
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

phase = sys.argv[1]
out = Path(os.environ['VISUAL_ARTIFACTS']) / phase
out.mkdir(parents=True, exist_ok=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'], env=isolated_environment())
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for width in (1440, 820, 390, 320):
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            page.goto(base, wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady')
            status = page.locator('#dashboard-basemap-status')
            original = status.inner_text()
            assert original and 'EPSG' in original
            page.locator('.scenario-panel').screenshot(path=out / f'{width}-default.png')
            if phase != 'before':
                assert status.evaluate('e => getComputedStyle(e).fontSize') == '12px'
                assert status.evaluate('e => e.scrollWidth <= e.clientWidth')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            # Stress wrapping without depending on external tile services.
            status.evaluate("e => e.textContent = '工程 EPSG:32650 · DEM / CRS.Simple · ' + 'LongCoordinateSystemIdentifier'.repeat(5)")
            page.locator('.scenario-panel').screenshot(path=out / f'{width}-long.png')
            if phase != 'before':
                assert status.evaluate('e => e.scrollWidth <= e.clientWidth')
                assert status.bounding_box()['height'] > 50
            status.evaluate('(e, text) => e.textContent = text', original)
            page.locator('#dashboard-basemap').select_option('offline')
            assert status.inner_text() == original
            page.close()
        browser.close()
    print(f'PASS {phase}: four widths, real status, long identifier wrapping, offline selection')
finally:
    server.terminate()
    server.wait()
