"""Chromium: whole-baseline q-dimensional test on the Ghilani & Wolf §17.8 GNSS network.

Clean data (no whole-baseline error) → no baseline is flagged by T_q; the same network with baseline FE shifted by
(+0.20, −0.12, +0.15) m (an injected whole-baseline gross error, ≈ 4× its weakest-direction MDB) → T_q flags FE, the
panel summary and the row tooltip show the joint test, the Markdown export carries the section and the component
indicators (r_i, MDB per axis) are still shown.  Synthetic injection on the book data, no reference-data claim.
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
from mixed_fixtures import gnss_files  # noqa: E402
from ctrlnet.fieldio import create_project  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-gnss-joint'))
out.mkdir(parents=True, exist_ok=True)
SHIFT = (0.20, -0.12, 0.15)


def run_case(inject):
    env = isolated_environment()
    env['PYTHONPATH'] = str(ROOT / 'src')
    db = Path(env['CTRLNET_DB'])
    pts, obs = gnss_files()
    if inject:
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
    create_project(db, pts, observations_text=obs, name='GNSS joint', crs='LOCAL', overwrite=True)
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port),
                               '--log-level', 'error'], env=env)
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
            page.fill('#measured-max-remove', '0')  # inspect only: keep every baseline in the final system
            page.evaluate('window.ctrlnetMeasured = null')
            page.click('#measured-run')
            page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
            data = page.evaluate('window.ctrlnetMeasured')
            comp = (data.get('components') or [data])[0]
            rel = comp['reliability']
            summ = rel['joint_summary']
            text = page.inner_text('#measured-summary')
            assert '整条基线联合检验' in text, text[:500]
            tips = page.evaluate('Array.from(document.querySelectorAll("#measured-obs tr[title]")).map(r => r.title)')
            assert len(tips) == 13 and all('T_q=' in t and 'λ0=' in t for t in tips), tips[:2]
            md = page.request.get(base + page.get_attribute('#measured-md', 'href'))
            assert md.ok and '整条基线联合检验（q 维）' in md.text() and 'doi:10.59490/tb.100' in md.text()
            obs_rows = {o['id']: o for o in comp['observations']}
            for o in obs_rows.values():  # component indicators are still there
                assert len(o['r_components']) == 3 and len(o['mdb_components']) == 3
            page.locator('#measured-result').screenshot(path=str(out / ('injected.png' if inject else 'clean.png')))
            assert not errors, errors
            browser.close()
        return summ, obs_rows
    finally:
        server.terminate()
        server.wait(timeout=10)


clean, _ = run_case(False)
assert clean['flagged'] == [], clean
print('PASS clean: no baseline flagged by T_q;', f"{clean['n_tested']} baselines, α={clean['alpha']}")
bad, rows = run_case(True)
assert 'FE' in bad['flagged'], bad
fe = rows['FE']['joint']
print(f"PASS injected FE: T_q={fe['statistic']:.1f} > χ²_{fe['alpha']}(3)={fe['critical_value']:.2f}; flagged={bad['flagged']}; "
      f"MDB {fe['mdb_min']:.1f}–{fe['mdb_max']:.1f} mm; component |w| max = {max(abs(v) for v in rows['FE']['statistic']):.2f}")
