"""Chromium status-footer evidence at desktop, tablet and phone widths."""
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
        for width in (1440, 820, 390, 320):
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            page.goto(base)
            page.wait_for_function('window.ctrlnetReady')
            footer = page.locator('#statusbar')
            footer.scroll_into_view_if_needed()
            footer.screenshot(path=out / f'{width}-footer.png')
            page.screenshot(path=out / f'{width}-context.png')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            for selector in ('#status-mode', '#status-coord', '#status-scale', '.status-attrib'):
                assert page.locator(selector).is_visible()
            page.select_option('#scenario-select', 'dem-opt')
            page.wait_for_function('window.ctrlnetScenarioReady === "dem-opt"')
            assert 'EPSG:32650' in page.locator('#status-scale').inner_text()
            # Exercise variable coordinate length without changing map event code.
            page.locator('#status-coord').evaluate("e => e.textContent = 'E 1234567.890 / N 9876543.210'")
            footer.screenshot(path=out / f'{width}-coordinates.png')
            assert footer.evaluate('e => e.scrollWidth <= e.clientWidth')
            page.close()
        browser.close()
    print('PASS: four widths, footer containment, coordinate text, scenario switching')
finally:
    proc.terminate()
    proc.wait(timeout=10)
