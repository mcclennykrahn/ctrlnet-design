"""Chromium: synthetic 80 mm blunder, inspection-only and automatic snooping."""
import csv
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys

from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-removal-limit'))
out.mkdir(parents=True, exist_ok=True)
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src')
path = Path(env['CTRLNET_DB'])
path.unlink()
# Reuse the test's deterministic simulated measurements; no reference-data claim.
runpy.run_path(str(ROOT / 'tests/test_measured.py'))['_simulated_project'](path)
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app',
                           '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(base, wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        page.locator('#measured-panel').scroll_into_view_if_needed()
        for value in ('0', '1', ''):
            page.fill('#measured-max-remove', value)
            with page.expect_response(lambda r: '/api/adjust/measured?' in r.url and r.request.resource_type == 'fetch') as pending:
                page.click('#measured-run')
            page.locator('#measured-max-remove').dispatch_event('change')
            links = page.locator('a[href*="/api/report?"]')
            assert links.count() > 0
            for link in links.all():
                href = link.get_attribute('href')
                assert ('max_remove=' + value in href) if value else ('max_remove=' not in href)
            response = pending.value
            assert response.ok
            data = response.json()
            page.wait_for_function('!document.querySelector("#measured-result").hidden && !document.querySelector("#measured-run").disabled')
            if value == '0':
                assert data['snooping']['removed'] == [] and data['snooping']['stopped_by_limit']
                assert data['n_active'] == data['n_observations']
                assert '探测因剔除上限或可解性保护停止' in page.inner_text('#measured-summary')
                assert '超限' in page.inner_text('#measured-obs')
                for fmt in ('md', 'csv', 'obs-csv', 'ellipse-csv', 'geojson', 'dxf'):
                    assert 'max_remove=0' in page.get_attribute('#measured-' + fmt, 'href')
                export = page.request.get(base + page.get_attribute('#measured-obs-csv', 'href'))
                assert export.ok
                rows = list(csv.DictReader(io.StringIO(export.text().lstrip('\ufeff'))))
                assert any(r['status'] == 'flagged' for r in rows)
                assert all(r['status'] != 'removed' for r in rows)
                page.locator('#measured-panel').screenshot(path=str(out / 'inspection-only.png'))
                page.locator('#measured-result').screenshot(path=str(out / 'flagged-results.png'))
            else:
                assert data['snooping']['removed'] == ['d3']
                assert data['global_test']['passed']
                if value == '':
                    assert 'max_remove=' not in response.url
                page.locator('#measured-result').screenshot(path=str(out / ('limited-results.png' if value else 'automatic-results.png')))
            print(f'PASS limit={value or "automatic"}: removed={data["snooping"]["removed"]}, active={data["n_active"]}')
        assert not errors, errors
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
