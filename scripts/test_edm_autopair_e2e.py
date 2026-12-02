"""Chromium check of the auto-pairing option (从工程已有观测自动配对取数) and the §4.4.5 GNSS height check.

The project holds trigonometric-height rows (A–B, B–C reciprocal, hand data of tests/test_edm_pair.py) and one one-way
distance C–D. The panel saves ``auto`` settings + a ``gnss_height`` definition, ticks the options, runs the check,
reads the tables and the pairing summary (including the unpaired item), checks the report links, then turns it off.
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
from ctrlnet.fieldio import create_project  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-autopair-'))
shots = Path(os.environ.get('VISUAL_ARTIFACTS') or tmp)
shots.mkdir(parents=True, exist_ok=True)
project = tmp / 'pair.sqlite'
create_project(project, "name,e,n,H,fixed\nA,0,0,100.000,1\nB,800,100,101.200,0\nC,1400,0,100.340,1\nD,1900,300,0,0\n",
               observations_text=("id,type,from,to,value,unit,zenith,zenith_unit,hi,ht\n"
                                  "t1,distance,A,B,800.700,m,89.91,deg,1.5,1.6\nt2,distance,B,A,800.700,m,90.074722,deg,1.4,1.6\n"
                                  "t3,distance,B,C,600.300,m,90.084444,deg,1.5,1.5\nt4,distance,C,B,600.300,m,89.920278,deg,1.5,1.5\n"
                                  "r1,distance,A,B,800.7012,m,,,,\nr2,distance,B,A,800.6998,m,,,,\nr3,distance,B,C,600.3003,m,,,,\nr4,distance,C,B,600.2990,m,,,,\n"
                                  "d5,distance,C,D,700.000,m,,,,\n"), name='pair', crs='LOCAL')
spec = {"auto": {"ranging": {"grade": "四等", "instrument_mm": 10, "a_mm": 2, "b_mm_per_km": 2}, "trig": {"grade": "四等"}},
        "gnss_height": {"n_height_points": 40, "checks": [
            {"from": "G1", "to": "G2", "d_km": 4.0, "dh_gnss_m": 1.0450, "dh_ref_m": 1.0000},
            {"from": "G2", "to": "G3", "d_km": 4.0, "dh_gnss_m": -0.5700, "dh_ref_m": -0.5000}]}}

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
        page = browser.new_page(viewport={'width': 1440, 'height': 1200})
        errors, external = [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda r: external.append(r.url) if not r.url.startswith((base, 'data:', 'blob:')) else None)
        page.goto(base + '/', wait_until='networkidle')
        page.evaluate("document.querySelector('#closure-check').open = true")
        page.evaluate("document.querySelector('#edm-defs-panel').open = true")
        assert not page.is_checked('#closure-auto-pair')
        page.fill('#edm-defs', '{"auto":{"trig":{"grade":"九级"}}}')
        page.click('#edm-save')
        page.wait_for_function("document.querySelector('#edm-save-status').textContent.includes('保存失败')")
        page.fill('#edm-defs', json.dumps(spec, ensure_ascii=False))
        page.click('#edm-save')
        page.wait_for_function("document.querySelector('#edm-save-status').textContent.includes('已保存')")
        page.check('#closure-edm')
        page.check('#closure-auto-pair')
        assert 'auto_pair=true' in page.get_attribute('#report-md', 'href')
        page.click('#closure-run')
        page.wait_for_selector('table[data-network="trig_height"] tbody tr', timeout=20000)
        rows = lambda net: page.eval_on_selector_all(f'table[data-network="{net}"] tbody tr',
                                                     "trs => trs.map(tr => Array.from(tr.children).map(td => td.textContent))")
        rng, trig, gh = rows('ranging'), rows('trig_height'), rows('gnss_height')
        assert [r[0] for r in rng] == ['A–B', 'B–C'] and '+1.40' in rng[0][4] and '+1.30' in rng[1][4], rng
        assert [r[0] for r in trig] == ['A–B', 'B–C'] and trig[0][5] == '合格', trig
        assert len(gh) == 2 and gh[0][2].startswith('+45.0（60.0）') and gh[0][3] == '合格' and gh[1][2].startswith('-70.0（60.0）') and gh[1][3] == '超限', gh
        status = page.inner_text('#closure-status')
        assert '自动配对·测距往返：配上 2 项，无法配对 1 项' in status and '无法配对 C–D：只有单向观测' in status, status
        assert '自动配对·三角高程：配上 2 项，无法配对 0 项' in status, status
        assert '卫星定位高程检验（GB 50026-2020 §4.4.5' in status and '检测点数 3，要求不少于 3：合格' in status, status
        page.locator('#closure-run').scroll_into_view_if_needed()
        page.evaluate("document.querySelector('#closure-status').scrollIntoView({block: 'center'})")
        page.screenshot(path=str(shots / 'edm_autopair_panel.png'))
        # 关掉自动配对：回到只用手填定义（这里没有 ranging / trig_height，所以只剩 gnss_height 表）
        page.uncheck('#closure-auto-pair')
        page.click('#closure-run')
        page.wait_for_function("!document.querySelector('table[data-network=\"ranging\"]') && document.querySelector('table[data-network=\"gnss_height\"]')")
        assert '自动配对' not in page.inner_text('#closure-status')
        page.uncheck('#closure-edm')
        assert not errors, errors
        assert not external, external
        browser.close()
    print('OK EDM auto-pair e2e: save, pair, tables, unpaired list, GNSS height, report links')
finally:
    server.terminate()
    try:
        server.wait(timeout=10)
    except Exception:
        server.kill()
