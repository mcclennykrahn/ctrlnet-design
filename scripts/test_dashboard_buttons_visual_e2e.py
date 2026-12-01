"""Responsive dashboard action targets and keyboard activation evidence."""
import os
from pathlib import Path
import subprocess
import sys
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
            page = browser.new_page(viewport={'width': width, 'height': 900})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base)
            page.wait_for_function('window.ctrlnetReady')
            for selector in ('#compare-versions', '#reload-registration'):
                button = page.locator(selector)
                button.scroll_into_view_if_needed()
                button.locator('..').screenshot(path=out / f'{width}-{selector[1:]}.png')
                if phase == 'after':
                    assert button.bounding_box()['height'] >= 44, (selector, button.bounding_box(), button.evaluate('e => getComputedStyle(e).minHeight'))
                    assert button.evaluate('e => e.scrollWidth <= e.clientWidth')
                    button.focus()
                    assert button.evaluate('e => e.matches(":focus-visible")')
                    if selector == '#compare-versions':
                        with page.expect_response(lambda r: '/api/scenarios/compare' in r.url and r.status == 200):
                            page.keyboard.press('Enter')
                        page.wait_for_function('document.querySelector("#version-comparison").textContent.length > 0')
                    else:
                        with page.expect_response(lambda r: '/api/registration' in r.url and r.status == 200):
                            page.keyboard.press('Space')
                        page.wait_for_function('document.querySelector("#reg-rms").textContent !== "—"')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors, errors
            page.close()
        browser.close()
    print(f'PASS {phase}: four-width Chromium action screenshots, containment; final targets and keyboard activation')
finally:
    server.terminate()
    server.wait(timeout=10)
