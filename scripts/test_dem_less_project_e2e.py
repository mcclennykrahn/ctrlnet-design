"""Chromium check: a project created by ``ctrlnet new`` (no DEM, local CRS, letter point names).

Builds Ghilani & Wolf Example 16.2 from generic CSV files in a temp folder, serves it, and checks
that the dashboard shows the network without the bundled sample DEM, disables terrain controls,
and that the measured panel reproduces the textbook adjustment (QTR removed, 12 dof).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-dem-less'))
out.mkdir(parents=True, exist_ok=True)
ref = json.loads((ROOT / 'data/reference/ghilani_example_16_2.json').read_text(encoding='utf-8'))
US = 1200 / 3937
tmp = tempfile.TemporaryDirectory(prefix='ctrlnet-demless-')
folder = Path(tmp.name)
pts = ['name,E,N,fixed'] + [f'{k},{v[0]},{v[1]},1' for k, v in ref['control'].items()]
pts += [f'{k},{v[0]},{v[1]},0' for k, v in ref['approximate'].items()]
rows = ['id,type,from,to,backsight,value,unit,sigma,a_mm,b_ppm']
rows += [f'{i},distance,{f},{t},,{v},usft,,{s * US * 1000:.6f},0' for i, f, t, v, s in ref['distances']]
rows += [f'{i},angle,{st},{fo},{b},{v},dms,{s},,' for i, b, st, fo, v, s in ref['angles']]
rows += [f'{i},azimuth,{f},{t},,{v},dms,{s},,' for i, f, t, v, s in ref['azimuths']]
(folder / 'pts.csv').write_text('\n'.join(pts) + '\n', encoding='utf-8')
(folder / 'obs.csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
env = dict(os.environ, CTRLNET_DB=str(folder / 'ghilani.sqlite'), CTRLNET_THESIS_DB=str(folder / 'engineering.sqlite'))
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
subprocess.run([sys.executable, '-m', 'ctrlnet.cli', 'new', env['CTRLNET_DB'], '--points', str(folder / 'pts.csv'),
                '--observations', str(folder / 'obs.csv'), '--unit', 'usft', '--crs', 'LOCAL', '--name', 'Ghilani 16.2'],
               env=env, check=True, capture_output=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'],
                          env=env, cwd=folder)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('CTRLNET_CHROME', '/opt/ungoogled-chromium/chrome'), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors, failed = [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('response', lambda r: failed.append(f'{r.status} {r.url}') if r.status >= 500 else None)
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        page.wait_for_timeout(600)
        sub = page.inner_text('#project-sub')
        terrain = page.inner_text('#terrain-status')
        hill_disabled = page.is_disabled('#lyr-hillshade') and page.is_disabled('#lyr-contours')
        offline_label = page.evaluate('document.querySelector("#dashboard-basemap option[value=offline]").textContent')
        warped_disabled = page.evaluate('document.querySelector("#dashboard-basemap option[value=\\"warped-dem\\"]").disabled')
        rasters = page.evaluate('document.querySelectorAll(".leaflet-hillshade-pane img").length')
        markers = page.evaluate('document.querySelectorAll(".leaflet-point-pane path, .leaflet-point-pane .leaflet-marker-icon").length')
        assert 'LOCAL' in sub and '无 DEM' in sub, sub
        assert '未配置 DEM' in terrain, terrain
        assert hill_disabled and warped_disabled and '无 DEM' in offline_label, (hill_disabled, warped_disabled, offline_label)
        assert rasters == 0, rasters
        assert markers == 4, markers
        reg_note = page.inner_text('#registration-status')
        footer = page.inner_text('#statusbar')
        assert '没有扫描图配准示例' in reg_note and page.is_disabled('#lyr-scan'), reg_note
        assert 'CRS LOCAL' in footer and '无 DEM' in footer and 'Copernicus' not in footer, footer
        assert page.evaluate('!!window.ctrlnetApp'), 'boot did not finish'
        assert not page.is_visible('#error-banner'), page.inner_text('#error-banner')
        page.screenshot(path=str(out / 'dashboard-dem-less.png'))
        box = page.locator('#map').bounding_box()
        for fx, fy in ((0.3, 0.3), (0.6, 0.6)):
            page.mouse.click(box['x'] + box['width'] * fx, box['y'] + box['height'] * fy)
        page.wait_for_timeout(400)
        profile_mode = page.inner_text('#profile-mode')
        assert '未配置 DEM' in profile_mode and not page.is_visible('#error-banner'), profile_mode
        page.locator('#measured-panel').scroll_into_view_if_needed()
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        data = page.evaluate('window.ctrlnetMeasured')
        removed = [o['id'] for o in data['observations'] if o['status'] == 'removed']
        assert removed == ['QTR'] and data['dof'] == 12, (removed, data['dof'])
        assert abs(data['sigma0_hat'] ** 2 - 0.1243) < 5e-4, data['sigma0_hat']
        page.locator('#measured-panel').screenshot(path=str(out / 'measured-dem-less.png'))
        assert not errors, errors
        assert not failed, failed
        browser.close()
    print(f'PASS DEM-less project: sub="{sub}", markers={markers}, hillshade rasters={rasters}, '
          f'measured dof={data["dof"]} sigma0^2={data["sigma0_hat"] ** 2:.4f} removed={removed}')
finally:
    server.terminate()
    server.wait()
