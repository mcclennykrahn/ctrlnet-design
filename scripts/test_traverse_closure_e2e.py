"""Chromium check of the traverse (GB 50026-2020 表 3.3.1) closure option in the dashboard's closure panel.

Builds a project from a collinear attached traverse (hand example of tests/test_traverse.py), saves the traverse
definition through the panel, ticks 导线检核 and the GNSS-sides reminder, runs the check and reads the table.
No thesis request, no external request.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_traverse import _project  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-traverse-'))
shots = Path(os.environ.get('VISUAL_ARTIFACTS') or tmp)
shots.mkdir(parents=True, exist_ok=True)
project = _project(tmp)  # P1 angle +10″ → f_β = +10″

env = dict(os.environ, CTRLNET_THESIS_DB=str(tmp / 'thesis.sqlite'))
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'ctrlnet.webmap', '--project', str(project), '--port', str(port),
                           '--log-level', 'error'], env=env, cwd=tmp)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1100})
        errors, external = [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda r: external.append(r.url) if not r.url.startswith((base, 'data:', 'blob:')) else None)
        page.goto(base + '/', wait_until='networkidle')
        page.evaluate("document.querySelector('#closure-check').open = true")
        page.evaluate("document.querySelector('#traverse-defs-panel').open = true")
        spec = ('[{"name":"T1","grade":"一级","kind":"attached","points":["P0","P1","P2","P3"],'
                '"rear":"Q0","front":"Q1"},'
                '{"name":"T2","grade":"三等","kind":"attached","points":["P0","P1","P2","P3"],'
                '"rear":"Q0","front":"Q1"}]')
        page.fill('#traverse-defs', spec)
        page.click('#traverse-save')
        page.wait_for_function("document.querySelector('#traverse-save-status').textContent.includes('已保存 2 条')")
        # bad definition is refused with the server's message
        page.fill('#traverse-defs', '[{"grade":"九级","kind":"closed","points":["A","B","C"]}]')
        page.click('#traverse-save')
        page.wait_for_function("document.querySelector('#traverse-save-status').textContent.includes('保存失败')")
        page.fill('#traverse-defs', spec)
        page.click('#traverse-save')
        page.wait_for_function("document.querySelector('#traverse-save-status').textContent.includes('已保存 2 条')")
        page.check('#closure-traverse')
        page.select_option('#closure-ring-sides', 'gb50026-2020')
        # report links follow the panel (traverse_check, ring_sides)
        href = page.get_attribute('#report-md', 'href')
        assert 'traverse_check=true' in href and 'ring_sides=gb50026-2020' in href, href
        page.click('#closure-run')
        page.wait_for_selector('table[data-network="traverse"] tbody tr', timeout=20000)
        rows = page.eval_on_selector_all('table[data-network="traverse"] tbody tr',
                                         "trs => trs.map(tr => Array.from(tr.children).map(td => td.textContent))")
        assert len(rows) == 2, rows
        t1, t2 = rows
        assert t1[0] == 'T1' and t1[1] == '一级' and t1[2] == '附合' and t1[7] == '合格', t1
        assert t2[0] == 'T2' and t2[1] == '三等' and t2[7].startswith('超限') and '方位角闭合差' in t2[7], t2
        assert '+10.0' in t1[5] and '±20.0' in t1[5] and '±7.2' in t2[5], (t1, t2)
        status = page.inner_text('#closure-status')
        assert '导线（GB 50026-2020 表 3.3.1）：2 条，1 条超限' in status and '测角中误差估值（参考）' in status, status
        md = page.get_attribute('#closure-md', 'href')
        assert 'traverse_check=true' in md
        page.locator('#closure-check').scroll_into_view_if_needed()
        page.screenshot(path=str(shots / 'traverse_closure_panel.png'))
        # unchecking turns it off again
        page.uncheck('#closure-traverse')
        page.click('#closure-run')
        page.wait_for_function("!document.querySelector('table[data-network=\"traverse\"]')")
        assert not errors, errors
        assert not external, external
        browser.close()
    print('OK traverse closure e2e: panel save, run, table, report links')
finally:
    server.terminate()
    try:
        server.wait(timeout=10)
    except Exception:
        server.kill()
