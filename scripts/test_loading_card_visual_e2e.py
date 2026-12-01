"""Hold initial project response to capture the real dashboard loading state."""
import argparse
from pathlib import Path
import subprocess
import sys
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    parser.add_argument('phase', choices=('before', 'after'))
    args = parser.parse_args()
    out = args.artifacts / args.phase
    out.mkdir(parents=True, exist_ok=True)
    port = str(_free_port())
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', port, '--log-level', 'error'], env=isolated_environment())
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable())
            for width, height in ((1440, 900), (390, 740), (320, 640)):
                for reduced in (False, True):
                    page = browser.new_page(viewport={'width': width, 'height': height}, reduced_motion='reduce' if reduced else 'no-preference')
                    pending = []
                    page.route('**/api/project', lambda route: pending.append(route))
                    page.goto(base, wait_until='domcontentloaded')
                    page.wait_for_timeout(350)
                    assert len(pending) == 1
                    assert page.locator('#loading').is_visible()
                    page.screenshot(path=str(out / f'{width}-{"reduced" if reduced else "normal"}.png'))
                    if args.phase == 'after':
                        card = page.locator('.loading-card')
                        box = card.bounding_box()
                        assert box['x'] >= 16 and box['x'] + box['width'] <= width - 16
                        assert box['y'] >= 0 and box['y'] + box['height'] <= height
                        assert card.evaluate('e => e.scrollWidth <= e.clientWidth')
                        assert page.locator('.spinner').evaluate('e => getComputedStyle(e).animationName') == ('none' if reduced else 'spin')
                    pending.pop().continue_()
                    page.wait_for_function('window.ctrlnetReady && window.ctrlnetApp')
                    assert page.locator('#loading').evaluate('e => e.classList.contains("hidden")')
                    assert page.locator('#loading').evaluate('e => getComputedStyle(e).pointerEvents') == 'none'
                    page.locator('#scenario-select').select_option('dem-opt')
                    page.wait_for_function('window.ctrlnetScenarioReady === "dem-opt"')
                    print(f'PASS {width}px reduced={reduced}: loading capture, dismissal and scenario interaction')
                    page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == '__main__':
    main()
