"""Chromium check: import a field-observation CSV in the dashboard, adjust, download exports.

The CSV is built from the demo scenario's own observations with seeded noise and one 60 mm
distance blunder, so the blunder must be the one removed. Runs on an isolated DB copy.
"""
import csv
import io
import json
import os
import random
import subprocess
import sys
from math import degrees
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from ctrlnet.store import load_project, snapshot  # noqa: E402
from ctrlnet.robust import _planar_truth  # noqa: E402
from ctrlnet.store import _build_network  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-field-io'))
out.mkdir(parents=True, exist_ok=True)
env = isolated_environment()
db = Path(env['CTRLNET_DB'])
project = load_project(db)
sid = project['metadata'].get('default_scenario') or project['scenarios'][0]['id']
payload = snapshot(db, sid)['payload']
points = [{'name': p['id'], 'E': p['e'], 'N': p['n'], 'fixed': p.get('role') == 'fixed'} for p in payload['points']]
rows = [r for r in payload['observations'] if r.get('enabled', True) and r['type'] in ('distance', 'angle', 'direction')]
network, enabled = _build_network(points, rows)
rng = random.Random(7)
buf = io.StringIO()
w = csv.writer(buf, lineterminator='\n')
w.writerow(['type', 'id', 'from', 'backsight', 'to', 'value', 'unit'])
blunder_id = None
for obs, row in zip(network.observations, enabled):
    truth, sigma, is_angle = _planar_truth(network, obs)
    value = float(truth[0]) + rng.gauss(0.0, float(sigma[0]))
    if row['type'] == 'distance':
        if blunder_id is None:
            blunder_id, value = row['id'], value + 0.060
        w.writerow(['distance', row['id'], row['from'], '', row['to'], f'{value:.4f}', 'm'])
    elif row['type'] == 'angle':
        w.writerow(['angle', row['id'], row['station'], row['rear'], row['front'], f'{degrees(value) % 360:.7f}', 'deg'])
    else:
        w.writerow(['direction', row['id'], row['station'], '', row['target'], f'{degrees(value) % 360:.7f}', 'deg'])
field = out / 'field_observations.csv'
field.write_text(buf.getvalue(), encoding='utf-8')

port = _free_port()
base = f'http://127.0.0.1:{port}'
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
        page.click('#measured-import summary')
        page.click('#measured-import-run')
        assert '请先选择' in page.inner_text('#measured-status')
        page.set_input_files('#measured-file', str(field))
        page.click('#measured-import-run')
        page.wait_for_function('window.ctrlnetMeasuredImport')
        imp = page.evaluate('window.ctrlnetMeasuredImport')
        assert imp['imported'] == len(enabled) and imp['updated'] == len(enabled) and imp['added'] == 0, imp
        page.locator('#measured-panel').screenshot(path=str(out / 'import-done.png'))
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        data = page.evaluate('window.ctrlnetMeasured')
        assert data['snooping']['removed'] == [blunder_id], (data['snooping'], blunder_id)
        assert data['sigma0_hat'] > 0.3, data['sigma0_hat']
        sizes = {}
        for fid in ('measured-csv', 'measured-obs-csv', 'measured-geojson', 'measured-dxf'):
            href = page.get_attribute('#' + fid, 'href')
            resp = page.request.get(base + href)
            assert resp.ok, (fid, resp.status)
            body = resp.body()
            sizes[fid] = len(body)
            (out / (fid + '.' + {'measured-csv': 'csv', 'measured-obs-csv': 'obs.csv', 'measured-geojson': 'geojson', 'measured-dxf': 'dxf'}[fid])).write_bytes(body)
        gj = json.loads((out / 'measured-geojson.geojson').read_text(encoding='utf-8'))
        assert any(f['properties'].get('status') == 'removed' for f in gj['features'])
        page.locator('#measured-panel').screenshot(path=str(out / 'field-io-panel.png'))
        assert not errors, errors
        browser.close()
    print(f'PASS field io: imported {imp["imported"]} (updated {imp["updated"]}), removed {data["snooping"]["removed"]} '
          f'(planted {blunder_id}), sigma0_hat={data["sigma0_hat"]:.3f}, dof={data["dof"]}, export bytes={sizes}')
finally:
    server.terminate()
    server.wait()
