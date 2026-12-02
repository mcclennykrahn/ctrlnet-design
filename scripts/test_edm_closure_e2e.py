"""Chromium check of the EDM ranging / trigonometric-height (GB 50026-2020 表 3.3.16、4.3.2) closure option.

Saves a ranging + trig_height definition through the closure panel (hand examples of tests/test_edm.py), ticks the
option, runs the check, reads both tables, checks report links, then turns the option off.
No thesis request, no external request.
"""
import json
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
from test_edm import FWD, BACK, _project, known_route  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-edm-'))
shots = Path(os.environ.get('VISUAL_ARTIFACTS') or tmp)
shots.mkdir(parents=True, exist_ok=True)
project = _project(tmp)
spec = {"ranging": [
    {"name": "S1", "grade": "三等", "instrument_mm": 10, "a_mm": 2, "b_mm_per_km": 2, "forward_sets": FWD, "back_sets": BACK},
    {"name": "S2", "grade": "三等", "instrument_mm": 10, "a_mm": 2, "b_mm_per_km": 2, "forward_sets": FWD,
     "back_sets": [[999.9890, 999.9890]]}],
    "trig_height": known_route(100.32)}  # W = +30 mm 超限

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
        page.evaluate("document.querySelector('#edm-defs-panel').open = true")
        # 默认关闭：不勾选时不出现这两张表
        assert not page.is_checked('#closure-edm')
        page.fill('#edm-defs', 'not json')
        page.click('#edm-save')
        page.wait_for_function("document.querySelector('#edm-save-status').textContent.includes('JSON 格式有误')")
        page.fill('#edm-defs', '{"ranging":[{"grade":"九级"}]}')
        page.click('#edm-save')
        page.wait_for_function("document.querySelector('#edm-save-status').textContent.includes('保存失败')")
        page.fill('#edm-defs', json.dumps(spec, ensure_ascii=False))
        page.click('#edm-save')
        page.wait_for_function("document.querySelector('#edm-save-status').textContent.includes('已保存：测距 2 条边，三角高程 2 条边')")
        page.check('#closure-edm')
        href = page.get_attribute('#report-md', 'href')
        assert 'edm_check=true' in href, href
        page.click('#closure-run')
        page.wait_for_selector('table[data-network="trig_height"] tbody tr', timeout=20000)
        rng = page.eval_on_selector_all('table[data-network="ranging"] tbody tr',
                                        "trs => trs.map(tr => Array.from(tr.children).map(td => td.textContent))")
        assert len(rng) == 2, rng
        assert rng[0][0] == 'S1' and rng[0][5] == '合格' and '+2.38' in rng[0][4] and '8.00' in rng[0][4], rng[0]
        assert rng[1][0] == 'S2' and rng[1][5].startswith('超限') and '往返较差' in rng[1][5], rng[1]
        trig = page.eval_on_selector_all('table[data-network="trig_height"] tbody tr',
                                         "trs => trs.map(tr => Array.from(tr.children).map(td => td.textContent))")
        assert len(trig) == 2 and trig[0][0] == 'A–B' and trig[0][5] == '合格', trig
        status = page.inner_text('#closure-status')
        assert '测距（GB 50026-2020 表 3.3.16）：2 条边，已判定 2 条；1 条超限' in status, status
        assert '电磁波测距三角高程（GB 50026-2020 表 4.3.2、4.3.3，四等）' in status and '2 项超限' in status, status
        assert 'W = +30.0 mm' in status and '提示：返测 3 测回，表 3.3.16 要求 4 测回' in status, status
        assert 'edm_check=true' in page.get_attribute('#closure-md', 'href')
        page.locator('#closure-check').scroll_into_view_if_needed()
        page.screenshot(path=str(shots / 'edm_closure_panel.png'))
        page.uncheck('#closure-edm')
        page.click('#closure-run')
        page.wait_for_function("!document.querySelector('table[data-network=\"ranging\"]')")
        assert not errors, errors
        assert not external, external
        browser.close()
    print('OK EDM closure e2e: panel save, run, both tables, report links')
finally:
    server.terminate()
    try:
        server.wait(timeout=10)
    except Exception:
        server.kill()
