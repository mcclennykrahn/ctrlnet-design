"""Chromium: σ0-unknown F test, joint (hybrid) design table and optional whole-baseline snooping (joint_snooping).

Ghilani & Wolf §17.8 GNSS network with baseline FE shifted by (+0.20, −0.12, +0.15) m (synthetic injection).
Default run (select off): the component w snooping removes FE, the joint summary shows both the χ² and the F test.
Select "F（σ0 未知）": the snooping history is joint (p-values), FE is removed, the Markdown says so.  The combined-design
Markdown (no observations) lists the q-dimensional table with λ0(3) = 10.903 and no F columns.
"""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_browser import chrome_executable
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from mixed_fixtures import build_hybrid, gnss_files  # noqa: E402
from ctrlnet.fieldio import create_project  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-gnss-joint-snooping'))
out.mkdir(parents=True, exist_ok=True)
SHIFT = (0.20, -0.12, 0.15)


def run_case():
    env = isolated_environment()
    env['PYTHONPATH'] = str(ROOT / 'src')
    db = Path(env['CTRLNET_DB'])
    pts, obs = gnss_files()
    lines = obs.strip().split('\n')
    head = lines[0].split(',')
    ix = [head.index(k) for k in ('dx', 'dy', 'dz')]
    for n, ln in enumerate(lines):
        cells = ln.split(',')
        if cells[0] == 'FE':
            for k, i in enumerate(ix):
                cells[i] = repr(float(cells[i]) + SHIFT[k])
            lines[n] = ','.join(cells)
    obs = '\n'.join(lines) + '\n'
    create_project(db, pts, observations_text=obs, name='GNSS joint snooping', crs='LOCAL', overwrite=True)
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

            def run(mode):
                page.select_option('#measured-joint-snooping', mode)
                page.evaluate('window.ctrlnetMeasured = null')
                page.click('#measured-run')
                page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
                data = page.evaluate('window.ctrlnetMeasured')
                return data, (data.get('components') or [data])[0]

            data, comp = run('')
            assert 'joint_snooping' not in comp['snooping'] and comp['snooping']['removed'] == ['FE'], comp['snooping']
            text = page.inner_text('#measured-summary')
            assert '整条基线联合检验' in text and 'σ0 未知的 F 检验' in text, text[:600]
            tips = page.evaluate('Array.from(document.querySelectorAll("#measured-obs tr[title]")).map(r => r.title)')
            assert tips and all('F=' in t for t in tips if 'T_q=' in t), tips[:2]
            res['default_removed'] = comp['snooping']['removed']
            data, comp = run('f')
            sn = comp['snooping']
            assert sn['joint_snooping'] == 'f' and sn['removed'] == ['FE'], sn
            h0 = sn['history'][0]
            assert h0['joint_test'] == 'f' and h0['candidate'] == 'FE' and h0['p_value'] < 1e-6 and h0['component'] is None, h0
            md = page.request.get(base + page.get_attribute('#measured-md', 'href'))
            assert md.ok and 'F（σ0 未知' in md.text() and 'Kok 1984' in md.text(), md.text()[:400]
            res['joint_f_p'] = h0['p_value']
            data, comp = run('chi2')
            assert comp['snooping']['joint_snooping'] == 'chi2' and comp['snooping']['removed'] == ['FE']
            bad = page.request.get(base + '/api/adjust/measured?joint_snooping=chi2&model=hybrid')
            assert bad.status == 422, bad.status
            page.locator('#measured-result').screenshot(path=str(out / 'joint_snooping.png'))
            assert not errors, errors
            browser.close()
        return res
    finally:
        server.terminate()
        server.wait(timeout=10)


def run_design():
    """Combined (hybrid) design of the UTM planar + levelling + GNSS fixture: q-dimensional table, no observations."""
    env = isolated_environment()
    env['PYTHONPATH'] = str(ROOT / 'src')
    build_hybrid(Path(env['CTRLNET_DB']))
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port),
                               '--log-level', 'error'], env=env)
    try:
        _wait_server(base + '/api/health')
        import urllib.request
        with urllib.request.urlopen(base + '/api/design/hybrid?format=md&zeta=plane', timeout=60) as resp:
            dm = resp.read().decode('utf-8')
        assert '整条基线联合检验' in dm and '10.903' in dm and 'F 临界值' not in dm and '设计阶段没有观测值' in dm, dm[-900:]
        with urllib.request.urlopen(base + '/api/adjust/measured?model=hybrid&zeta=plane&format=md', timeout=120) as resp:
            am = resp.read().decode('utf-8')
        assert '整条基线联合检验' in am and 'F 临界值' in am and 'Kok 1984' in am, am[-900:]
    finally:
        server.terminate()
        server.wait(timeout=10)


r = run_case()
run_design()
print('PASS default w snooping removes FE; F-test shown in summary and tooltips')
print(f"PASS joint snooping f: FE removed first, p={r['joint_f_p']:.2e}; chi2 mode removes FE; hybrid + joint → 422; "
      f"hybrid design table (λ0(3)=10.903, no F columns) and hybrid adjustment table with F columns")
