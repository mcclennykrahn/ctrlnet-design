"""Dashboard editor entry: responsive screenshots and real navigation."""
import os
from pathlib import Path
import subprocess
import sys
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

phase = os.environ.get('VISUAL_PHASE', 'after')
out = Path(os.environ['VISUAL_ARTIFACTS']) / phase
out.mkdir(parents=True, exist_ok=True)
base = f'http://127.0.0.1:{_free_port()}'
proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', base.rsplit(':', 1)[1], '--log-level', 'error'], env=isolated_environment())
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        for width in (1440, 820, 390, 320):
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base, wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady === true')
            link = page.locator('.scenario-panel a[href="/thesis"]')
            link.scroll_into_view_if_needed()
            page.locator('.scenario-panel').screenshot(path=str(out / f'{width}-entry.png'))
            page.screenshot(path=str(out / f'{width}-dashboard.png'), full_page=True)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            if phase == 'after':
                box = link.bounding_box()
                assert box['height'] >= 44
                assert link.evaluate('e => e.scrollWidth <= e.clientWidth')
                link.focus()
                assert link.evaluate('e => e.matches(":focus-visible")')
                page.keyboard.press('Enter')
                page.wait_for_url(base + '/thesis')
                page.wait_for_selector('#calculate')
            assert not errors, errors
            page.close()
        browser.close()
    print(f'PASS {phase}: four viewport screenshots and containment' + ('; 44px entry, focus and Enter navigation' if phase == 'after' else ''))
finally:
    proc.terminate()
    proc.wait(timeout=10)
