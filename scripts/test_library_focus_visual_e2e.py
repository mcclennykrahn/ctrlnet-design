"""Chromium evidence for keyboard focus row tracking."""
import json
import os
from pathlib import Path
import subprocess
import sys
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable


def main():
    phase = os.environ.get('VISUAL_PHASE', 'after')
    out = Path(os.environ['VISUAL_ARTIFACTS']) / phase
    out.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{_free_port()}'
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', base.rsplit(':', 1)[1], '--log-level', 'error'], env=isolated_environment())
    evidence = []
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            for width, height in ((1440, 900), (390, 844), (740, 360)):
                page = browser.new_page(viewport={'width': width, 'height': height})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                if phase == 'before':
                    css = subprocess.check_output(['git', 'show', 'aafb08e:src/ctrlnet/webmap/static/thesis.css'], text=True)
                    page.route('**/thesis.css*', lambda route: route.fulfill(body=css, content_type='text/css'))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelectorAll('#point-body tr').length > 0")
                page.wait_for_timeout(3500)
                page.locator('#engineering-panel').evaluate('(el) => el.open = false')
                for kind in ('point', 'line', 'angle'):
                    rows = page.locator(f'#{kind}-table tbody tr')
                    values = rows.all_inner_texts()
                    control = rows.nth(1).locator('select, button').first
                    control.focus()
                    page.keyboard.press("Tab")
                    page.keyboard.press("Shift+Tab")
                    page.mouse.move(0, 0)
                    page.screenshot(path=str(out / f'{width}-{kind}-focus.png'))
                    style = rows.nth(1).evaluate("el => ({background: getComputedStyle(el).backgroundColor, accent: getComputedStyle(el.cells[0]).boxShadow})")
                    if phase == 'after':
                        assert style['background'] == 'rgb(226, 241, 233)', style
                        assert 'rgb(34, 104, 81)' in style['accent'], style
                        assert control.evaluate('el => el === document.activeElement')
                        assert rows.all_inner_texts() == values
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        control.evaluate('el => el.blur()')
                        assert rows.nth(1).evaluate('el => getComputedStyle(el).backgroundColor') == 'rgb(247, 250, 248)'
                    evidence.append(dict(width=width, height=height, library=kind, rows=rows.count(), **style))
                assert not errors, errors
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(f'PASS {phase}: three libraries, desktop/phone/landscape; row focus and unchanged content')
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
