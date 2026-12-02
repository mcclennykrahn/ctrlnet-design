"""Chromium: import same-session baseline covariances through the UI, adjust, read the session test, report with joint_snooping.

Ghilani & Wolf §17.8 GNSS network; the cross blocks (0.3 × the second baseline's own covariance for AC–AE and BD–BF) are a
synthetic file written here.  Checks: the import select + file input, the status text, the measured result carries the
correlation block, the Markdown has the session table, /api/report?joint_snooping=f is 200 and notes the option, and a
bad file is a readable error (project unchanged).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

from e2e_browser import chrome_executable
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from mixed_fixtures import gnss_files  # noqa: E402
from ctrlnet.fieldio import create_project  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-gnss-correlation'))
out.mkdir(parents=True, exist_ok=True)


def flat(c):
    a = np.asarray(c, dtype=float).reshape(-1)
    return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]])


def session_file():
    g = json.loads((ROOT / 'data' / 'reference' / 'ghilani_section_17_8_gps.json').read_text(encoding='utf-8'))
    by = {b['id']: b for b in g['baselines']}
    sessions = []
    for a, b in (('AC', 'AE'), ('BD', 'BF')):
        ca, cb = flat(by[a]['cov']), flat(by[b]['cov'])
        x = 0.3 * cb
        sessions.append({'id': f'S_{a}{b}', 'baselines': [a, b], 'covariance': np.block([[ca, x], [x.T, cb]]).tolist()})
    return json.dumps({'sessions': sessions})


def main():
    env = isolated_environment()
    env['PYTHONPATH'] = str(ROOT / 'src')
    db = Path(env['CTRLNET_DB'])
    pts, obs = gnss_files()
    create_project(db, pts, observations_text=obs, name='GNSS session covariance', crs='LOCAL', overwrite=True)
    good = out / 'sessions.json'
    good.write_text(session_file(), encoding='utf-8')
    bad = out / 'bad.json'
    bad.write_text('{"sessions": [{"id": "S", "baselines": ["AC", "NOPE"], "covariance": [[1,0,0,0,0,0],[0,1,0,0,0,0],[0,0,1,0,0,0],[0,0,0,1,0,0],[0,0,0,0,1,0],[0,0,0,0,0,1]]}]}',
                   encoding='utf-8')
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port),
                               '--log-level', 'error'], env=env)
    res = {}
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base + '/', wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady')
            page.locator('#measured-panel').scroll_into_view_if_needed()

            def run():
                page.evaluate('window.ctrlnetMeasured = null')
                page.click('#measured-run')
                page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
                data = page.evaluate('window.ctrlnetMeasured')
                return (data.get('components') or [data])[0]

            comp = run()
            assert 'correlation' not in comp, 'no import: independent baselines'
            page.evaluate('document.querySelector("#measured-format").closest("details").open = true')
            page.select_option('#measured-format', 'session-covariance')
            page.set_input_files('#measured-file', str(bad))
            page.click('#measured-import-run')
            page.wait_for_function('document.querySelector("#measured-status").textContent.includes("导入失败")')
            assert 'NOPE' in page.inner_text('#measured-status')
            assert 'correlation' not in run()
            page.set_input_files('#measured-file', str(good))
            page.click('#measured-import-run')
            page.wait_for_function('document.querySelector("#measured-status").textContent.includes("已导入 2 个时段")')
            comp = run()
            cor = comp['correlation']
            assert cor['n_groups'] == 2 and cor['n_cross_blocks'] == 2, cor
            gj = comp['reliability']['group_joint']
            assert len(gj) == 2 and all(g['q'] == 6 for g in gj)
            res['session_T6'] = [round(g['statistic'], 3) for g in gj]
            md = page.request.get(base + page.get_attribute('#measured-md', 'href'))
            assert md.ok and '同一时段相关基线的联合检验' in md.text() and 'q = 3×基线数' in md.text()
            rep = page.request.get(base + '/api/report?scenario=base&format=md&joint_snooping=f')
            assert rep.ok and '--measured-joint-snooping f' in rep.text() and '同一时段相关基线的联合检验' in rep.text(), rep.text()[:300]
            assert page.request.get(base + '/api/report?scenario=base&format=md&joint_snooping=zzz').status == 422
            page.locator('#measured-result').screenshot(path=str(out / 'session_covariance.png'))
            assert not errors, errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)
    return res


r = main()
print(f"PASS session-covariance import via UI (bad file → readable error, project unchanged); "
      f"correlation block + 2 session T_6 tests {r['session_T6']}; report with joint_snooping=f; default unchanged without import")
