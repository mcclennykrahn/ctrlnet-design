"""Chromium check for the neutral editor page ``/editor`` (``--no-thesis`` product mode).

Edits (map click + library forms), adjusts, exports and saves a named engineering project without any
thesis service: no ``/api/thesis`` request, no thesis SQLite, ``/thesis`` is 404, no thesis wording on the page.
"""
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
tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-editor-'))
project = tmp / 'demo.sqlite'
shutil.copy(ROOT / 'data/sample/demo_project.sqlite', project)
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
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors, thesis_requests, external = [], [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda r: thesis_requests.append(r.url) if '/api/thesis' in r.url or '/api/engineering' in r.url else None)
        page.on('request', lambda r: external.append(r.url) if not r.url.startswith((base, 'data:', 'blob:')) else None)
        page.goto(base + '/editor', wait_until='networkidle')
        page.wait_for_selector('.leaflet-container')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetThesis.map')
        assert page.title().startswith('控制网编辑器'), page.title()
        body = page.inner_text('body')
        for word in ('论文', '徐州', '算例'):
            assert word not in body, (word, body[:400])
        assert page.locator('.btn-example').count() == 0 and page.locator('#stage-select').count() == 0
        assert page.inner_text('#point-count') == '0', 'editor must start empty'

        # 1) four points by clicking the map around Nanjing (a place that is not in any sample)
        page.evaluate("window.ctrlnetThesis.map.setView([32.05, 118.78], 15)")
        page.wait_for_timeout(500)
        pts = [(32.052, 118.776), (32.052, 118.784), (32.047, 118.784), (32.047, 118.776)]
        for lat, lon in pts:
            xy = page.evaluate("([lat, lon]) => { const p = window.ctrlnetThesis.map.latLngToContainerPoint([lat, lon]);"
                               " const r = document.getElementById('map').getBoundingClientRect(); return [r.left + p.x, r.top + p.y]; }", [lat, lon])
            page.mouse.click(xy[0], xy[1])
            page.wait_for_function("window.ctrlnetThesis.state.busy === false", timeout=5000)
            page.wait_for_timeout(1200)  # let applyState's fit animation settle before the next click
        page.wait_for_function("document.querySelectorAll('#point-body tr').length === 4", timeout=10000)

        # 2) lines and angles through the library forms
        for a, b in [(1, 2), (2, 3), (3, 4), (4, 1), (1, 3)]:
            page.fill('#line-start', str(a)); page.fill('#line-end', str(b)); page.click('#add-line')
            page.wait_for_timeout(150)
        for b, s, f in [(2, 1, 4), (1, 2, 3), (2, 3, 4), (3, 4, 1)]:
            page.fill('#angle-back', str(b)); page.fill('#angle-station', str(s)); page.fill('#angle-fore', str(f)); page.click('#add-angle')
            page.wait_for_timeout(150)
        page.wait_for_function("document.querySelectorAll('#line-body tr').length === 5", timeout=10000)
        page.wait_for_function("document.querySelectorAll('#angle-body tr').length === 4", timeout=10000)

        # 3) first two points are known control points
        for row in range(2):
            page.locator('#point-body tr').nth(row).locator('select').select_option('known')
            page.wait_for_timeout(250)
        for box in page.locator('#observed-edge-list input[type=checkbox]').all():
            if not box.is_checked(): box.check(); page.wait_for_timeout(120)
        for box in page.locator('#observed-angle-list input[type=checkbox]').all():
            if not box.is_checked(): box.check(); page.wait_for_timeout(120)

        # 4) adjust, export
        page.click('#calculate')
        page.wait_for_selector('#result-box:not(.hidden)', timeout=20000)
        m_value = page.text_content('#result-m').strip()
        assert m_value not in ('', '—'), m_value
        note = page.text_content('#result-note')
        assert '论文' not in note, note
        badge = page.text_content('#result-badge').strip()
        assert badge == '未设限差，不判定', badge
        assert '未设限差，不判定' in page.text_content('#result-message')
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.satisfied') is None
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.tolerance_mm') is None
        # 新平差引擎、严格单位：接口给 units=strict，页面不再是缩放口径
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.units') == 'strict'
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.engine') == 'adjustment'
        assert '严格单位' in note and 'mm²/″²' in note and '缩放' not in note, note
        strict_mp = page.evaluate('window.ctrlnetThesis.state.lastResult.mp_mm')
        assert m_value.startswith(f'{strict_mp:.2f} mm'), (m_value, strict_mp)
        shots = Path(os.environ.get('VISUAL_ARTIFACTS') or tmp)
        shots.mkdir(parents=True, exist_ok=True)
        page.locator('#result-box').scroll_into_view_if_needed()
        page.locator('#result-box').screenshot(path=str(shots / 'editor_strict_result.png'))
        page.click('#export-coords')
        page.wait_for_selector('#export-modal:not(.hidden)')
        text = page.inner_text('#export-text')
        assert len(text.strip().splitlines()) >= 4, text
        page.click('#close-export')

        # 4b) 填写点位限差后才判定（严格 mm，不预设 20）。输入框 change 会自动重算，不要再点计算（会叠套 setBusy，把按钮卡住）。
        page.fill('#tolerance-input', '20')
        page.locator('#tolerance-input').press('Tab')
        page.wait_for_function("window.ctrlnetThesis.state.lastResult && window.ctrlnetThesis.state.lastResult.tolerance_mm === 20 && !window.ctrlnetThesis.state.busy", timeout=20000)
        page.wait_for_function("!document.getElementById('save-project').disabled", timeout=5000)
        assert page.evaluate('window.ctrlnetThesis.state.lastResult.satisfied') is False
        assert '不满足精度要求' in page.text_content('#result-badge')
        assert '依据：工程设定的点位限差' in page.text_content('#result-message')

        # 5) legacy named save + neutral engineering panel (shared engineering projects)
        page.fill('#project-name', '测试工程')
        page.click('#save-project')
        page.wait_for_function("document.querySelectorAll('#project-select option').length > 1", timeout=10000)
        page.fill('#engineering-name', 'neutral-eng')
        page.click('#engineering-save')
        page.wait_for_function("document.querySelectorAll('#engineering-scenario option').length >= 1", timeout=10000)
        # open the saved engineering scenario back into the editor (neutral bridge; page reloads to /editor)
        page.on('dialog', lambda d: d.accept())
        page.click('#engineering-open')
        page.wait_for_url(base + '/editor', timeout=10000)
        page.wait_for_function("document.querySelectorAll('#point-body tr').length === 4", timeout=10000)
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetThesis.map')
        panel_text = page.inner_text('#engineering-panel')
        assert '论文' not in panel_text, panel_text[:300]
        status = page.request.get(base + '/thesis').status
        browser.close()
    assert not errors, errors
    assert not thesis_requests, thesis_requests
    assert not external, external
    assert status == 404, status
    assert not (tmp / 'thesis.sqlite').exists(), 'thesis SQLite must not exist'
    assert (tmp / 'editor.sqlite').exists()
    print('OK editor page e2e: M =', m_value)
finally:
    server.terminate()
    server.wait(timeout=10)
    shutil.rmtree(tmp, ignore_errors=True)
