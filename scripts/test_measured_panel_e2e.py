"""Chromium check of the dashboard measured-adjustment panel (demo project, no network)."""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-measured-panel'))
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
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        page.locator('#measured-panel').scroll_into_view_if_needed()
        page.select_option('#measured-robust', 'igg3')
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        data = page.evaluate('window.ctrlnetMeasured')
        rows = page.locator('#measured-obs tr').count()
        assert rows == data['n_observations'], (rows, data['n_observations'])
        status = page.inner_text('#measured-status')
        assert '实测平差完成' in status
        href = page.get_attribute('#measured-md', 'href')
        assert 'format=md' in href
        md = page.request.get(base + href)
        assert md.ok and md.text().startswith('# 实测平差报告')
        page.locator('#measured-panel').screenshot(path=str(out / 'measured-panel.png'))
        assert not errors, errors
        browser.close()
    print(f'PASS measured panel: {rows} observations, sigma0_hat={data["sigma0_hat"]:.3g}, status="{status[:60]}"')
finally:
    server.terminate()
    server.wait()
