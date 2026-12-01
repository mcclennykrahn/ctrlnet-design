"""Chromium check: the basemap choice is stored in the project file, not only in the browser.

Dashboard and editor: choose a basemap in one browser context, then open a fresh context
(empty localStorage) against the same server/project file and confirm the choice is restored.
Isolated DB copies; online tiles may or may not load (only the selected id is asserted).
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-basemap-persist'))
out.mkdir(parents=True, exist_ok=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('CTRLNET_CHROME', '/opt/ungoogled-chromium/chrome'), args=['--no-sandbox'])
        errors = []

        def page_in_new_context():
            ctx = browser.new_context(viewport={'width': 1440, 'height': 1000})
            page = ctx.new_page()
            page.on('pageerror', lambda err: errors.append(str(err)))
            return ctx, page

        # Dashboard
        ctx, page = page_in_new_context()
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady && window.ctrlnetBasemap')
        page.select_option('#dashboard-basemap', 'road')
        page.evaluate('''() => { const el = document.getElementById("dem-overlay-opacity"); el.value = "60";
            el.dispatchEvent(new Event("input", {bubbles: true})); }''')
        page.wait_for_function('window.ctrlnetBasemapSaved && window.ctrlnetBasemapSaved.ok')
        ctx.close()
        row = sqlite3.connect(env['CTRLNET_DB']).execute('SELECT metadata_json FROM projects').fetchone()[0]
        assert '"basemap": "road"' in row or '"basemap":"road"' in row, row[:300]
        ctx, page = page_in_new_context()
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady && window.ctrlnetBasemap')
        restored = page.evaluate('window.ctrlnetBasemap.id')
        opacity = page.input_value('#dem-overlay-opacity')
        local = page.evaluate('Object.keys(localStorage).filter(k => k.startsWith("ctrlnet:basemap:")).length')
        assert restored == 'road' and opacity == '60', (restored, opacity)
        page.screenshot(path=str(out / 'dashboard-restored.png'))
        ctx.close()

        # Editor
        ctx, page = page_in_new_context()
        page.goto(base + '/thesis', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetBasemap')
        page.select_option('#basemap-select', 'satellite')
        page.check('#basemap-dem-overlay')
        page.wait_for_function('window.ctrlnetBasemapSaved && window.ctrlnetBasemapSaved.ok')
        ctx.close()
        ctx, page = page_in_new_context()
        page.goto(base + '/thesis', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetBasemap')
        editor_restored = page.evaluate('window.ctrlnetBasemap.id')
        overlay = page.is_checked('#basemap-dem-overlay')
        assert editor_restored == 'satellite' and overlay, (editor_restored, overlay)
        page.screenshot(path=str(out / 'editor-restored.png'))
        ctx.close()
        assert not errors, errors
        browser.close()
    print(f'PASS basemap persistence: dashboard restored {restored} (opacity {opacity}%, fresh context with empty localStorage, ctrlnet:basemap keys after restore: {local}); '
          f'editor restored {editor_restored} with DEM overlay {overlay}')
finally:
    server.terminate()
    server.wait()
