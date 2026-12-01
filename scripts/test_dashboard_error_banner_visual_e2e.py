"""Capture the dashboard's registration error at desktop and phone widths."""
import argparse
from pathlib import Path
import subprocess
import sys

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable


def capture(folder, phase):
    folder.mkdir(parents=True, exist_ok=True)
    port = str(_free_port())
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app',
                               '--port', port, '--log-level', 'error'], env=isolated_environment())
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=chrome_executable())
            for width, height in ((1440, 900), (390, 740), (320, 640)):
                page = browser.new_page(viewport={'width': width, 'height': height})
                page.goto(base)
                page.wait_for_function('window.ctrlnetReady && window.ctrlnetApp')
                banner = page.locator('#error-banner')
                assert banner.is_hidden()
                detail = '配准资源不可用 · ' + '0123456789abcdef' * 4
                page.route('**/api/registration/demo', lambda route: route.fulfill(
                    status=503, json={'detail': detail}))
                page.locator('#reload-registration').click()
                banner.wait_for()
                assert detail in banner.inner_text()
                page.screenshot(path=str(folder / f'{width}.png'))
                fits = banner.evaluate('e => e.scrollWidth <= e.clientWidth')
                print(f'{width}px: content fits = {fits}')
                if phase == 'after':
                    assert fits
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    assert banner.evaluate('e => getComputedStyle(e).fontSize') == '14px'
                page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    parser.add_argument('phase', choices=('before', 'after'))
    args = parser.parse_args()
    capture(args.artifacts / args.phase, args.phase)
