"""Chromium check for product mode: ``ctrlnet-web --no-thesis`` hides the thesis entry and bridge panel.

Default mode must still show both; --no-thesis must not create the thesis SQLite or load /thesis.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-nothesis-'))
project = tmp / 'demo.sqlite'
shutil.copy(ROOT / 'data/sample/demo_project.sqlite', project)
env = dict(os.environ, CTRLNET_THESIS_DB=str(tmp / 'thesis.sqlite'))
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')


def run(extra):
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'ctrlnet.webmap', '--project', str(project), '--port', str(port),
                               '--log-level', 'error', *extra], env=env, cwd=tmp)
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.goto(base + '/', wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady')
            page.wait_for_timeout(800)
            result = dict(panel=page.evaluate('!!document.getElementById("engineering-panel")'),
                          entry=page.evaluate('document.querySelectorAll(".editor-entry").length'),
                          thesis=page.request.get(base + '/thesis').status, errors=errors)
            browser.close()
        return result
    finally:
        server.terminate()
        server.wait(timeout=10)


default = run([])
assert default['panel'] and default['entry'] == 1 and default['thesis'] == 200 and not default['errors'], default
assert (tmp / 'thesis.sqlite').exists()
(tmp / 'thesis.sqlite').unlink()
for suffix in ('-wal', '-shm'):
    (tmp / f'thesis.sqlite{suffix}').unlink(missing_ok=True)
product = run(['--no-thesis'])
assert not product['panel'] and product['entry'] == 0 and product['thesis'] == 404 and not product['errors'], product
assert not (tmp / 'thesis.sqlite').exists(), 'thesis SQLite must not be created in --no-thesis mode'
print('OK', default, product)
shutil.rmtree(tmp, ignore_errors=True)
