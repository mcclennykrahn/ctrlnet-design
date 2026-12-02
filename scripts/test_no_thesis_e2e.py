"""Chromium check for product mode: ``ctrlnet-web --no-thesis`` replaces the thesis entry with the neutral editor.

Default mode must still show the thesis entry; --no-thesis must not create the thesis SQLite or load /thesis,
keeps the engineering panel (neutral bridge) and points the editor entry at /editor.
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
env = dict(os.environ, CTRLNET_THESIS_DB=str(tmp / 'thesis.sqlite'), CTRLNET_EDITOR_DB=str(tmp / 'editor.sqlite'))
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
                          href=page.evaluate('(document.querySelector(".editor-entry") || {}).getAttribute ? document.querySelector(".editor-entry").getAttribute("href") : null'),
                          text=page.evaluate('(document.querySelector(".editor-entry") || {textContent: ""}).textContent'),
                          panel_text=page.evaluate('(document.getElementById("engineering-panel") || {innerText: ""}).innerText'),
                          editor=page.request.get(base + '/editor').status,
                          thesis=page.request.get(base + '/thesis').status, errors=errors)
            browser.close()
        return result
    finally:
        server.terminate()
        server.wait(timeout=10)


default = run([])
assert default['panel'] and default['entry'] == 1 and default['thesis'] == 200 and not default['errors'], default
assert default['href'] == '/thesis' and '论文编辑器' in default['text'] and default['editor'] == 200, default
assert (tmp / 'thesis.sqlite').exists()
(tmp / 'thesis.sqlite').unlink()
for suffix in ('-wal', '-shm'):
    (tmp / f'thesis.sqlite{suffix}').unlink(missing_ok=True)
product = run(['--no-thesis'])
assert product['panel'] and product['entry'] == 1 and product['thesis'] == 404 and not product['errors'], product
assert product['href'] == '/editor' and '论文' not in product['text'] and product['editor'] == 200, product
assert '论文' not in product['panel_text'], product['panel_text'][:200]
assert not (tmp / 'thesis.sqlite').exists(), 'thesis SQLite must not be created in --no-thesis mode'
print('OK', {k: v for k, v in default.items() if k != 'panel_text'}, {k: v for k, v in product.items() if k != 'panel_text'})
shutil.rmtree(tmp, ignore_errors=True)
