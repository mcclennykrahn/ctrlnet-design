"""Inspector guidance screenshots and selection regression using isolated data."""
import os
import subprocess
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

phase = sys.argv[1]
out = Path(os.environ['VISUAL_ARTIFACTS']) / phase
out.mkdir(parents=True, exist_ok=True)
port = str(_free_port())
base = 'http://127.0.0.1:' + port
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', port, '--log-level', 'error'], env=isolated_environment())
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable())
        for width in (1440, 820, 390, 320):
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base)
            page.wait_for_function('window.ctrlnetReady')
            panel = page.locator('#inspector').locator('..')
            panel.screenshot(path=out / f'{width}-initial.png')
            for state in ('initial', 'switched'):
                if state == 'switched':
                    page.select_option('#scenario-select', 'dem-opt')
                    page.wait_for_function('window.ctrlnetScenarioReady === "dem-opt"')
                    panel.screenshot(path=out / f'{width}-switched.png')
                if phase != 'before':
                    guide = page.locator('.inspector-guide')
                    assert guide.locator('strong').inner_text() == '选择地图对象'
                    assert guide.locator('li').all_text_contents() == ['控制点 · 坐标与精度', '观测线 · 距离与净空', '误差椭圆 · 误差与方向']
                    assert guide.evaluate('e => e.scrollWidth <= e.clientWidth')
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            # Registered GCPs overlap network points in the sample; hide that overlay.
            page.locator('#lyr-gcp').uncheck()
            page.locator('#map .point-marker').first.click(force=True)
            assert page.locator('#inspector .kv').count() > 0
            assert 'E / N' in page.locator('#inspector dt').all_text_contents()
            assert '点位 mp' in page.locator('#inspector dt').all_text_contents()
            assert page.locator('.inspector-guide').count() == 0
            panel.screenshot(path=out / f'{width}-selected.png')
            assert not errors, errors
            page.close()
        browser.close()
    print('PASS', phase, 'four widths; initial/switch guidance and point inspection')
finally:
    server.terminate()
    server.wait(timeout=10)
