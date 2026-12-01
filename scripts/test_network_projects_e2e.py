"""Chromium check: levelling, 3-D GNSS and mixed planar+levelling projects in the dashboard.

Projects are built from the Ghilani & Wolf reference files by ``tests/mixed_fixtures.py`` (the mixed
project is a labelled composite of Examples 16.2 and 12.1).  For each project a real uvicorn server is
started on a free port; the measured panel is run in Chromium and the rendered sections, rows and
numbers are checked against the books.  The levelling project additionally goes through the panel's
observation import with a 40 mm blunder on AB, which Baarda snooping must remove.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from mixed_fixtures import US_FT, build  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-network-projects'))
out.mkdir(parents=True, exist_ok=True)
summary = {}


def run_panel(page, base):
    page.goto(base + '/', wait_until='networkidle')
    page.wait_for_function('window.ctrlnetReady')
    page.locator('#measured-panel').scroll_into_view_if_needed()
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    return page.evaluate('window.ctrlnetMeasured')


def exports(page, base, kind):
    sizes = {}
    for fid in ('measured-md', 'measured-csv', 'measured-obs-csv', 'measured-geojson', 'measured-dxf'):
        resp = page.request.get(base + page.get_attribute('#' + fid, 'href'))
        assert resp.ok, (kind, fid, resp.status)
        body = resp.body()
        sizes[fid] = len(body)
        (out / f'{kind}-{fid}.txt').write_bytes(body)
    return sizes


with tempfile.TemporaryDirectory(prefix='ctrlnet-netproj-') as temp, sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
    for kind in ('gnss', 'leveling', 'mixed'):
        db = Path(temp) / f'{kind}.sqlite'
        created = build(kind, db)
        env = dict(os.environ, CTRLNET_DB=str(db), CTRLNET_THESIS_DB=str(Path(temp) / f'{kind}-eng.sqlite'),
                   PYTHONPATH=str(ROOT / 'src') + os.pathsep + os.environ.get('PYTHONPATH', ''))
        port = _free_port()
        base = f'http://127.0.0.1:{port}'
        server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--host', '127.0.0.1',
                                   '--port', str(port), '--log-level', 'error'], env=env)
        try:
            _wait_server(base + '/api/health')
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            rec = {'created': {k: created.get(k) for k in ('observations', 'fixed', 'fixed_h', 'fixed_3d')}}
            if kind == 'leveling':
                field = out / 'leveling_blunder.csv'
                field.write_text('type,id,from,to,value,sigma_mm\nleveling,AB,A,B,10.549,6\n', encoding='utf-8')
                page.goto(base + '/', wait_until='networkidle')
                page.wait_for_function('window.ctrlnetReady')
                page.locator('#measured-panel').scroll_into_view_if_needed()
                page.click('#measured-import summary')
                page.set_input_files('#measured-file', str(field))
                page.click('#measured-import-run')
                page.wait_for_function('window.ctrlnetMeasuredImport')
                imp = page.evaluate('window.ctrlnetMeasuredImport')
                assert imp['updated'] == 1 and imp['added'] == 0, imp
                rec['import'] = {k: imp[k] for k in ('imported', 'updated', 'added', 'version')}
            data = run_panel(page, base)
            sections = page.eval_on_selector_all('#measured-summary dt.measured-section', 'els => els.map(e => e.textContent)')
            groups = page.eval_on_selector_all('#measured-obs tr.measured-group', 'els => els.map(e => e.textContent)')
            rows = page.eval_on_selector_all('#measured-obs tr:not(.measured-group)', 'els => els.map(e => [...e.children].map(c => c.textContent))')
            status = page.inner_text('#measured-status')
            comps = data['components']
            if kind == 'gnss':
                c = comps[0]
                assert data['network_types'] == ['gnss3d'] and sections == ['GNSS 三维网'] and len(rows) == 13
                assert c['dof'] == 27 and round(c['sigma0_hat'] ** 2, 4) == 0.6135, c['sigma0_hat']
                assert rows[0][0] == 'AC A→C' and rows[0][1].count('/') == 2 and rows[0][1].endswith('mm')
                rec['measured'] = {'dof': c['dof'], 'sigma0_hat': c['sigma0_hat'], 'vtpv': c['vtpv'],
                                   'C_XYZ': [p for p in c['points'] if p['name'] == 'C'][0]['X']}
            elif kind == 'leveling':
                c = comps[0]
                assert sections == ['水准网（高程）'] and len(rows) == 6
                assert c['snooping']['removed'] == ['AB'], c['snooping']
                ab = [r for r in rows if r[0].startswith('AB ')][0]
                assert ab[3] == '已剔除', ab
                rec['measured'] = {'removed': c['snooping']['removed'], 'dof': c['dof'], 'sigma0_hat': c['sigma0_hat'],
                                   'initial_chi2_passed': c['global_test_initial']['passed'],
                                   'H': {p['name']: p['H'] for p in c['points']}}
            else:
                assert data['network_types'] == ['planar', 'leveling'] and sections == ['平面网', '水准网（高程）']
                assert groups == ['平面网', '水准网（高程）'] and len(rows) == 19 + 6
                assert data['snooping']['removed'] == ['QTR'] and data['dof'] == 12
                lev = comps[0]
                h = {p['name']: p['H'] for p in lev['points']}
                assert abs(h['R'] - 448.1087) < 1e-4 and abs(h['S'] - 453.4685) < 1e-4 and abs(h['T'] - 444.9436) < 1e-4
                rec['measured'] = {'planar_dof': data['dof'], 'planar_sigma0_hat': data['sigma0_hat'],
                                   'removed': data['snooping']['removed'],
                                   'RST_usft': {p['name']: [p['E'] / US_FT, p['N'] / US_FT] for p in data['points']},
                                   'leveling_dof': lev['dof'], 'leveling_sigma0_hat': lev['sigma0_hat'], 'H': h}
            rec['sections'], rec['rows'], rec['status'] = sections, len(rows), status
            # map: lines per network kind, control points, top statistics
            layers = page.request.get(base + '/api/layers?terrain=false&scenario=base').json()
            obs_layer = next(l for l in layers['layers'] if l['id'] == 'observations')['geojson']['features']
            pts_layer = next(l for l in layers['layers'] if l['id'] == 'points')['geojson']['features']
            line_kinds = {}
            for f in obs_layer:
                line_kinds[f['properties']['kind']] = line_kinds.get(f['properties']['kind'], 0) + 1
            fixed = sorted(f['properties']['name'] for f in pts_layer if f['properties']['fixed'])
            top = page.inner_text('#top-stats')
            expect = {'gnss': ({'gnss3d': 13}, ['A', 'B'], '最大 σ3D'),
                      'leveling': ({'leveling': 6}, ['A'], '最大 σH'),
                      'mixed': ({'distance': 6, 'angle': 24, 'leveling': 6}, ['Q'], '最大 σH')}[kind]
            assert line_kinds == expect[0], line_kinds
            assert fixed == expect[1], fixed
            assert expect[2] in top and ('最大 mp' in top) == (kind == 'mixed'), top
            rec['map'] = {'line_kinds': line_kinds, 'fixed': fixed, 'top_stats': top.replace('\n', ' ')}
            # click one non-planar line and read the inspector
            target = 'gnss3d' if kind == 'gnss' else 'leveling'
            page.evaluate("""kind => { const map = window.ctrlnetMap || null; let hit = null;
                document.querySelectorAll('path.leaflet-interactive').forEach(el => {
                  if (!hit && el.getAttribute('stroke') === (kind === 'gnss3d' ? '#c084fc' : '#f59e0b')) hit = el; });
                if (hit) hit.dispatchEvent(new MouseEvent('click', {bubbles: true})); return !!hit; }""", target)
            page.wait_for_function('document.querySelector("#inspector").textContent.includes("r_i / MDB")', timeout=10000)
            insp = page.inner_text('#inspector')
            assert ('ΔX / ΔY / ΔZ' in insp) if kind == 'gnss' else ('高差 dh' in insp), insp
            rec['inspector'] = insp.replace('\n', ' ')[:200]
            page.screenshot(path=str(out / f'{kind}-inspector.png'))
            rec['exports'] = exports(page, base, kind)
            md = (out / f'{kind}-measured-md.txt').read_text(encoding='utf-8')
            assert ('## 水准网（高程）' in md) or ('## GNSS 三维网' in md), md[:400]
            report = page.request.get(base + '/api/report?scenario=base')
            rec['report_status'] = report.status
            assert report.ok, report.status
            page.locator('#measured-panel').screenshot(path=str(out / f'{kind}-measured-panel.png'))
            page.screenshot(path=str(out / f'{kind}-dashboard.png'), full_page=False)
            assert not errors, errors
            rec['page_errors'] = errors
            summary[kind] = rec
            page.close()
        finally:
            server.terminate()
            server.wait(timeout=20)
    browser.close()

(out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float), encoding='utf-8')
print(json.dumps(summary, ensure_ascii=False, indent=1, default=float))
print('network projects e2e OK')
