"""Chromium check for the neutral editor's grade-table choice, custom grade form and local-origin form.

``/editor`` (``--no-thesis``): builds a square through the API, switches to the verified GB 50026-2020 table, enters an
invalid then a valid custom grade, adjusts with each, then moves the local-coordinate origin of an imported local project.
No thesis request, no thesis SQLite, no external request.
"""
import json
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
sys.path.insert(0, str(ROOT / 'src'))
tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-grades-'))
shots = Path(os.environ.get('VISUAL_ARTIFACTS') or tmp)
shots.mkdir(parents=True, exist_ok=True)
project = tmp / 'demo.sqlite'
shutil.copy(ROOT / 'data/sample/demo_project.sqlite', project)

# a local-coordinate project: the built-in worked example 2, produced in a scratch directory (not served)
from fastapi.testclient import TestClient  # noqa: E402
from ctrlnet.webmap.app import create_app  # noqa: E402
scratch = Path(tempfile.mkdtemp(prefix='ctrlnet-grades-src-'))
with TestClient(create_app(project, thesis_db=scratch / 't.sqlite', editor_db=scratch / 'e.sqlite')) as c:
    local_json = c.post('/api/thesis/examples/2').json()
shutil.rmtree(scratch, ignore_errors=True)
assert local_json['projection']['local'] is True

env = dict(os.environ, CTRLNET_THESIS_DB=str(tmp / 'thesis.sqlite'), CTRLNET_EDITOR_DB=str(tmp / 'editor.sqlite'))
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
port = _free_port()
base = f'http://127.0.0.1:{port}'
server = subprocess.Popen([sys.executable, '-m', 'ctrlnet.webmap', '--project', str(project), '--port', str(port),
                           '--log-level', 'error', '--no-thesis'], env=env, cwd=tmp)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1100})
        errors, bad_requests = [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda r: bad_requests.append(r.url) if '/api/thesis' in r.url or not r.url.startswith((base, 'data:', 'blob:')) else None)

        def shot(selector, path):
            # viewport picture of one control group; the shared engineering panel (sticky) is hidden for the picture only
            page.evaluate("document.querySelectorAll('#engineering-panel').forEach(n => { n.style.display = 'none'; })")
            page.locator(selector).evaluate("n => n.scrollIntoView({block: 'center'})")
            page.wait_for_timeout(200)
            box = page.locator(selector).bounding_box()
            page.screenshot(path=path, clip={'x': max(box['x'] - 10, 0), 'y': max(box['y'] - 10, 0),
                                              'width': box['width'] + 20, 'height': min(box['height'] + 20, 1000)})
            page.evaluate("document.querySelectorAll('#engineering-panel').forEach(n => { n.style.display = ''; })")

        def post(path, body):
            r = page.request.post(base + path, data=json.dumps(body), headers={'Content-Type': 'application/json'})
            assert r.ok, (path, r.status, r.text())
            return r.json()

        # square near Nanjing, grade 一级, everything observed
        for lon, lat in [(118.776, 32.052), (118.784, 32.052), (118.784, 32.047), (118.776, 32.047)]:
            post('/api/editor/points', {'lon': lon, 'lat': lat})
        for a, b in [('1', '2'), ('2', '3'), ('3', '4'), ('4', '1'), ('1', '3')]:
            post('/api/editor/lines', {'from': a, 'to': b})
        for back, st, fore in [('2', '1', '4'), ('1', '2', '3'), ('2', '3', '4'), ('3', '4', '1')]:
            post('/api/editor/angles', {'backsight': back, 'station': st, 'foresight': fore})
        for pid in ('p1', 'p2'):
            assert page.request.patch(base + f'/api/editor/points/{pid}', data=json.dumps({'fixed': True}),
                                      headers={'Content-Type': 'application/json'}).ok
        state = page.request.get(base + '/api/editor/state').json()
        post('/api/editor/network', {'grade': '一级', 'observed_edges': [l['id'] for l in state['lines']],
                                     'observed_angles': [a['id'] for a in state['angles']]})
        page.goto(base + '/editor', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetThesis.map')
        page.wait_for_function("document.querySelectorAll('#point-body tr').length === 4")
        page.select_option('#grade-select', '一级')  # the page suggests a grade from the mean side until one is chosen by hand
        page.wait_for_function("window.ctrlnetThesis.state.data.network.grade === '一级'")

        # 1) default table is the unverified built-in one; the comparison lists the 7 inconsistent values
        page.click('#grade-config > summary')
        assert '未核对' in page.inner_text('#grade-table-badge'), page.inner_text('#grade-table-badge')
        assert '7 项不一致' in page.inner_text('#grade-table-note'), page.inner_text('#grade-table-note')
        page.click('#grade-verify > summary')
        assert page.locator('#grade-verify-body tr').count() == 7
        assert '18/25' in page.inner_text('#grade-verify-count')
        page.click('#calculate')
        page.wait_for_selector('#result-box:not(.hidden)', timeout=20000)
        base_mp = page.evaluate('window.ctrlnetThesis.state.lastResult.mp_paper_mm')
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.grade_params.b_ppm') == 10

        # 2) switch to the verified GB 50026-2020 table: 一级 b = 20 mm/km, calculation changes
        page.select_option('#grade-table-select', 'gb50026-2020')
        page.wait_for_function("window.ctrlnetThesis.state.data.network.grade_table === 'gb50026-2020'")
        assert '已核对' in page.inner_text('#grade-table-badge')
        row = page.locator('#grade-table-body tr', has_text='一级').inner_text()
        assert '20' in row and '1/20000' in row, row
        page.click('#calculate')
        page.wait_for_function("window.ctrlnetThesis.state.lastResult && window.ctrlnetThesis.state.lastResult.grade_params.source === 'gb50026-2020'", timeout=20000)
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.grade_params.b_ppm') == 20
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.mp_paper_mm') != base_mp
        shot('#grade-config', path=str(shots / 'editor_grade_standard_table.png'))

        # 3) custom grade: invalid input is refused with a message, valid input is stored and used
        page.fill('#cg-angle', '3'); page.fill('#cg-a', '0'); page.fill('#cg-b', '0'); page.fill('#cg-den', '30000')
        page.click('#cg-save')
        page.wait_for_function("document.getElementById('cg-status').classList.contains('grade-status-bad')", timeout=5000)
        assert page.evaluate('window.ctrlnetThesis.state.data.network.custom_grade') is None
        assert '不能同时为 0' in page.inner_text('#cg-status')
        page.fill('#cg-a', '4'); page.fill('#cg-b', '3')
        page.click('#cg-save')
        page.wait_for_function("window.ctrlnetThesis.state.data.network.grade === '自定义'", timeout=5000)
        assert page.input_value('#grade-select') == '自定义'
        assert page.evaluate('window.ctrlnetThesis.state.data.network.custom_grade.a_mm') == 4
        page.click('#calculate')
        page.wait_for_function("window.ctrlnetThesis.state.lastResult && window.ctrlnetThesis.state.lastResult.grade === '自定义'", timeout=20000)
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.mw_arcsec') == 3
        shot('#grade-config', path=str(shots / 'editor_grade_custom.png'))
        # reload: the custom grade lives in the project (draft), not the page
        page.reload(wait_until='networkidle')
        page.wait_for_function("window.ctrlnetThesis && window.ctrlnetThesis.state.data")
        assert page.input_value('#grade-select') == '自定义' and page.input_value('#cg-a') == '4'
        # clearing falls back to a table grade
        page.click('#grade-config > summary') if not page.evaluate("document.getElementById('grade-config').open") else None
        page.click('#cg-clear')
        page.wait_for_function("window.ctrlnetThesis.state.data.network.grade === '二级' && !window.ctrlnetThesis.state.data.network.custom_grade", timeout=5000)

        # 4) local origin: import a local-coordinate project, move its origin, plane coordinates stay
        post('/api/editor/import/json', local_json)
        page.reload(wait_until='networkidle')
        page.wait_for_function("window.ctrlnetThesis && window.ctrlnetThesis.state.data && window.ctrlnetThesis.state.data.points.length > 0")
        before = page.evaluate("window.ctrlnetThesis.state.data.points.map(p => [p.x, p.y, p.lat, p.lon])")
        page.click('#local-origin-box > summary')
        assert '默认' in page.inner_text('#local-origin-badge')
        assert '局部坐标' in page.inner_text('#lo-status')
        page.fill('#lo-lat', '32.05'); page.fill('#lo-lon', '118.78')
        page.click('#lo-apply')
        page.wait_for_function("window.ctrlnetThesis.state.data.local_origin.custom === true", timeout=8000)
        after = page.evaluate("window.ctrlnetThesis.state.data.points.map(p => [p.x, p.y, p.lat, p.lon])")
        assert [a[:2] for a in after] == [b[:2] for b in before]
        assert all(abs(a[2] - 32.05) < 0.5 and abs(a[3] - 118.78) < 0.5 for a in after) and after[0][2:] != before[0][2:]
        assert '已自定义' in page.inner_text('#local-origin-badge')
        shot('#local-origin-box', path=str(shots / 'editor_local_origin.png'))
        # invalid value is refused by the server and shown, project unchanged
        page.fill('#lo-lat', '95'); page.click('#lo-apply')
        page.wait_for_function("document.getElementById('lo-status').textContent.includes('超出范围')", timeout=5000)
        assert page.evaluate("window.ctrlnetThesis.state.data.points.map(p => [p.x, p.y, p.lat, p.lon])") == after
        # reset
        page.click('#lo-reset')
        page.wait_for_function("window.ctrlnetThesis.state.data.local_origin.custom === false", timeout=8000)
        assert page.evaluate("window.ctrlnetThesis.state.data.points.map(p => [p.x, p.y])") == [b[:2] for b in before]
        status = page.request.get(base + '/thesis').status
        browser.close()
    assert not errors, errors
    assert not bad_requests, bad_requests
    assert status == 404
    assert not (tmp / 'thesis.sqlite').exists()
    print('OK editor grades e2e: table switch, custom grade, local origin')
finally:
    server.terminate()
    server.wait(timeout=10)
    shutil.rmtree(tmp, ignore_errors=True)
