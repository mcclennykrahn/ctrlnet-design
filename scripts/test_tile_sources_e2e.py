"""Chromium check of the project imagery sources panel (dashboard and neutral editor) against a LOCAL mock tile server.

- add an XYZ template and a WMTS layer (GetCapabilities, CGCS2000-style 'c' matrix set) through the panel
- the map really loads their tiles (through the local server), the required attribution is on the map
- the browser never talks to the upstream server and never sees the key
- a keyed source: key typed once, project file keeps no key, failure reasons are attributed
- the choice survives a fresh browser context (stored in the project file)
No external network is used.
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from tile_mock import GOOD_KEY, MockServer  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-tile-sources'))
out.mkdir(parents=True, exist_ok=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'], env=env)


def fill_xyz(page, label, url, attribution, extra=None):
    page.click('#tile-sources-panel summary:has-text("影像来源")') if not page.is_visible('#tile-sources-panel .ts-note') else None
    if not page.is_visible('#tile-sources-panel .ts-form-body input[type=url]'):
        page.click('#tile-sources-panel summary:has-text("添加 XYZ 模板")')
    form = page.locator('#tile-sources-panel .ts-form').first
    form.locator('label:has-text("名称") input').fill(label)
    form.locator('label:has-text("URL 模板") input').fill(url)
    form.locator('label:has-text("署名") input').fill(attribution)
    form.locator('label:has-text("允许本机/内网地址") input').check()
    for key, value in (extra or {}).items():
        form.locator(f'label:has-text("{key}") input').fill(value)
    form.locator('button[type=submit]').click()


try:
    _wait_server(base + '/api/health')
    with MockServer() as plain, MockServer(require_key=True) as keyed, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        errors, requests = [], []

        def new_page():
            ctx = browser.new_context(viewport={'width': 1440, 'height': 1000})
            page = ctx.new_page()
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.on('request', lambda req: requests.append(req.url))
            return ctx, page

        # ---------------- dashboard ----------------
        ctx, page = new_page()
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady && window.ctrlnetBasemap')
        page.click('#tile-sources-panel summary:has-text("影像来源")')
        page.click('#tile-sources-panel summary:has-text("添加 XYZ 模板")')
        fill_xyz(page, 'Mock XYZ imagery', plain.base + '/xyz/{z}/{x}/{y}.png', '© Mock Mapping <i>2026</i>', {'最大缩放': '12'})
        page.wait_for_selector('#tile-sources-panel .ts-row[data-id="mock-xyz-imagery"]')
        assert page.locator('#dashboard-basemap option[value="mock-xyz-imagery"]').count() == 1
        page.select_option('#dashboard-basemap', 'mock-xyz-imagery')
        page.wait_for_function('window.ctrlnetBasemap.id === "mock-xyz-imagery" && window.ctrlnetBasemap.state === "ready"', timeout=30000)
        attribution = page.inner_text('.leaflet-control-attribution')
        assert '© Mock Mapping <i>2026</i>' in attribution, attribution  # escaped text, shown literally
        assert page.locator('.leaflet-control-attribution i').count() == 0
        n_tiles = page.locator('#xyz-map .leaflet-tile-loaded').count()
        assert n_tiles > 0, n_tiles
        page.screenshot(path=str(out / 'dashboard-xyz.png'))

        # probe button
        page.click('#tile-sources-panel .ts-row[data-id="mock-xyz-imagery"] button:has-text("探测")')
        page.wait_for_function('document.querySelector("#tile-sources-panel .ts-status").textContent.includes("探测成功")')

        # WMTS via GetCapabilities (CGCS2000-style geographic matrix set)
        page.click('#tile-sources-panel summary:has-text("添加 WMTS")')
        wm = page.locator('#tile-sources-panel .ts-form').nth(1)
        wm.locator('label:has-text("Capabilities 地址") input').fill(plain.base + '/wmts')
        wm.locator('label:has-text("允许本机/内网地址") input').first.check()
        wm.locator('button:has-text("读取 GetCapabilities")').click()
        page.wait_for_selector('#tile-sources-panel .ts-caps:not([hidden])')
        assert 'Mock Provider' in page.inner_text('#tile-sources-panel .ts-caps-info')
        layers = page.locator('#tile-sources-panel .ts-caps label:has-text("图层") select option').all_inner_texts()
        assert len(layers) == 4, layers
        page.select_option('#tile-sources-panel .ts-caps label:has-text("图层") select', 'img_c')
        tms = page.locator('#tile-sources-panel .ts-caps label:has-text("矩阵集") select option').all_inner_texts()
        assert any('✓ c' in t and '4490' in t for t in tms), tms
        page.select_option('#tile-sources-panel .ts-caps label:has-text("图层") select', 'gk')
        gk = page.locator('#tile-sources-panel .ts-caps label:has-text("矩阵集") select option').first.evaluate('o => [o.disabled, o.textContent, o.title]')
        assert gk[0] and '✗' in gk[1] and '高斯' in gk[2], gk
        page.select_option('#tile-sources-panel .ts-caps label:has-text("图层") select', 'img_c')
        wm.locator('.ts-caps label:has-text("署名") input').fill('© CGCS2000 mock')
        wm.locator('.ts-caps label:has-text("允许本机/内网地址") input').check()
        wm.locator('.ts-caps button:has-text("添加 WMTS 来源")').click()
        page.wait_for_selector('#tile-sources-panel .ts-row[data-id="img-c"]')
        page.select_option('#dashboard-basemap', 'img-c')
        page.wait_for_function('window.ctrlnetBasemap.id === "img-c" && window.ctrlnetBasemap.state === "ready"', timeout=30000)
        assert page.locator('#xyz-map .leaflet-tile-loaded').count() > 0
        assert '© CGCS2000 mock' in page.inner_text('.leaflet-control-attribution')
        page.screenshot(path=str(out / 'dashboard-wmts-c.png'))

        # keyed source: key typed in the panel, kept in server memory only
        page.click('#tile-sources-panel summary:has-text("添加 XYZ 模板")') if not page.is_visible('#tile-sources-panel .ts-form-body input[type=url]') else None
        fill_xyz(page, 'Keyed imagery', keyed.base + '/xyz/{z}/{x}/{y}.png?tk={key}', '© Keyed', {'密钥参数': 'tk', '密钥值': GOOD_KEY, '最大缩放': '12'})
        page.wait_for_selector('#tile-sources-panel .ts-row[data-id="keyed-imagery"]')
        page.select_option('#dashboard-basemap', 'keyed-imagery')
        page.wait_for_function('window.ctrlnetBasemap.id === "keyed-imagery" && window.ctrlnetBasemap.state === "ready"', timeout=30000)

        # failing source: attributed reason in the status line, falls back honestly
        fill_xyz(page, 'Broken imagery', plain.base + '/status/404/{z}/{x}/{y}', '© Broken')
        page.wait_for_selector('#tile-sources-panel .ts-row[data-id="broken-imagery"]')
        page.select_option('#dashboard-basemap', 'broken-imagery')
        page.wait_for_function('window.ctrlnetBasemap.id !== "broken-imagery" && window.ctrlnetBasemap.failure', timeout=40000)
        failure = page.evaluate('window.ctrlnetBasemap.failure')
        assert 'Broken imagery' in failure and ('未找到' in failure or '404' in failure), failure
        page.wait_for_function('window.ctrlnetBasemapSaved && window.ctrlnetBasemapSaved.ok')

        # the browser only ever talked to the local server for imagery, and never saw the key
        mock_ports = {str(plain.server_address[1]), str(keyed.server_address[1])}
        direct = [u for u in requests if any(f'127.0.0.1:{p}' in u for p in mock_ports)]
        assert not direct, direct[:3]
        assert not [u for u in requests if GOOD_KEY in u], 'key reached the browser'
        assert GOOD_KEY not in page.content()
        ctx.close()

        db = sqlite3.connect(env['CTRLNET_DB'])
        meta = db.execute('SELECT metadata_json FROM projects').fetchone()[0]
        db.close()
        assert 'tile_sources' in meta and '"mock-xyz-imagery"' in meta and 'keyed-imagery' in meta and GOOD_KEY not in meta, meta[:200]
        raw = Path(env['CTRLNET_DB']).read_bytes()
        assert GOOD_KEY.encode() not in raw

        # fresh browser context: sources and the selected one come back from the project file
        ctx, page = new_page()
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady && window.ctrlnetBasemap')
        page.select_option('#dashboard-basemap', 'mock-xyz-imagery')
        page.wait_for_function('window.ctrlnetBasemapSaved && window.ctrlnetBasemapSaved.ok')
        ctx.close()
        ctx, page = new_page()
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady && window.ctrlnetBasemap')
        restored = page.evaluate('window.ctrlnetBasemap.id')
        assert restored == 'mock-xyz-imagery', restored
        assert page.locator('#tile-sources-panel .ts-row').count() == 4
        # delete one
        page.click('#tile-sources-panel summary:has-text("影像来源")')
        page.once('dialog', lambda d: d.accept())
        page.click('#tile-sources-panel .ts-row[data-id="broken-imagery"] button:has-text("删除")')
        page.wait_for_function('document.querySelectorAll("#tile-sources-panel .ts-row").length === 3')
        assert page.locator('#dashboard-basemap option[value="broken-imagery"]').count() == 0
        ctx.close()

        # ---------------- neutral editor ----------------
        ctx, page = new_page()
        page.goto(base + '/editor', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetThesis.map && window.ctrlnetBasemap')
        page.click('#tile-sources-panel summary:has-text("影像来源")')
        page.click('#tile-sources-panel summary:has-text("添加 XYZ 模板")')
        fill_xyz(page, 'Editor imagery', plain.base + '/xyz/{z}/{x}/{y}.png', '© Editor Mock', {'最大缩放': '12'})
        page.wait_for_selector('#tile-sources-panel .ts-row[data-id="editor-imagery"]')
        assert page.locator('#tile-sources-panel .ts-row button:has-text("导出当前视野")').count() == 0
        page.select_option('#basemap-select', 'editor-imagery')
        page.wait_for_function('window.ctrlnetBasemap.id === "editor-imagery" && window.ctrlnetBasemap.state === "ready"', timeout=30000)
        assert '© Editor Mock' in page.inner_text('.leaflet-control-attribution')
        page.wait_for_function('window.ctrlnetBasemapSaved && window.ctrlnetBasemapSaved.ok')
        page.screenshot(path=str(out / 'editor-xyz.png'))
        ctx.close()
        ctx, page = new_page()  # draft restored in a fresh context
        page.goto(base + '/editor', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetThesis.map && window.ctrlnetBasemap')
        page.wait_for_function('window.ctrlnetBasemap.id === "editor-imagery"', timeout=30000)
        ctx.close()

        # thesis mode page is unchanged: no panel, no source routes
        ctx, page = new_page()
        page.goto(base + '/thesis', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetThesis && window.ctrlnetBasemap')
        assert page.locator('#tile-sources-panel').count() == 0
        assert [o for o in page.locator('#basemap-select option').evaluate_all('els => els.map(e => e.value)') if o not in ('offline', 'satellite', 'road')] == []
        ctx.close()
        assert not errors, errors
        browser.close()
    print(f'PASS tile sources: XYZ + WMTS(c) + keyed + failing source on the dashboard, XYZ in the editor; '
          f'{n_tiles} tiles shown, attribution displayed, no direct upstream request, key absent from browser/project file; restored {restored}')
finally:
    server.terminate()
    server.wait()
