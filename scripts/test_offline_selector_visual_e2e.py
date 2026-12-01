"""Offline tiles selector visual evidence using isolated sample databases."""
import argparse
import json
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
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', port, '--log-level', 'error'], env=isolated_environment())
    evidence = []
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable())
            for width in (1440, 820, 390, 320):
                page = browser.new_page(viewport={'width': width, 'height': 900})
                page.goto(base, wait_until='networkidle')
                page.wait_for_function('window.ctrlnetReady === true')
                control = page.locator('#offline-tiles')
                control.scroll_into_view_if_needed()
                page.screenshot(path=str(out / f'{width}-selector.png'))
                box = control.bounding_box()
                evidence.append({'width': width, 'box': box, 'value': control.input_value(), 'options': control.locator('option').all_text_contents()})
                if args.phase == 'after':
                    assert box['height'] >= 44
                    assert box['x'] >= 0 and box['x'] + box['width'] <= width
                    assert control.evaluate('e => getComputedStyle(e).colorScheme') == 'dark'
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    control.focus()
                    page.keyboard.press('Tab')
                    page.keyboard.press('Shift+Tab')
                    assert control.evaluate('e => e.matches(":focus-visible")')
                    page.screenshot(path=str(out / f'{width}-focus.png'))
                    control.select_option('')
                    assert control.input_value() == ''
                    page.locator('#lyr-contours').uncheck()
                    page.locator('#lyr-contours').check()
                    page.locator('#scenario-select').select_option('dem-opt')
                    page.wait_for_function('window.ctrlnetScenarioReady === "dem-opt"')
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(f'PASS {args.phase}: four widths; ' + ('44px containment, dark styling, keyboard focus, off selection, layers and scenario switch' if args.phase == 'after' else 'baseline selector captures'))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
