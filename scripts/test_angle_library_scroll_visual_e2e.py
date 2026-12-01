"""Matched Chromium evidence for the bounded thesis angle library."""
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
            for width, height in ((1440, 900), (820, 900), (390, 844), (320, 568), (740, 360)):
                page = browser.new_page(viewport={'width': width, 'height': height})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                if phase == 'before':
                    css = subprocess.check_output(['git', 'show', 'ecf6207:src/ctrlnet/webmap/static/thesis.css'], text=True)
                    page.route('**/thesis.css*', lambda route: route.fulfill(body=css, content_type='text/css'))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelectorAll('#angle-body tr').length > 0")
                page.wait_for_timeout(3500)
                page.locator('#engineering-panel').evaluate('(el) => el.open = false')
                panel = page.locator('#panel-angles')
                region = panel.locator('.table-wrap')
                panel.scroll_into_view_if_needed()
                page.screenshot(path=str(out / f'{width}-start.png'))
                rows = page.locator('#angle-body tr').count()
                values = page.locator('#angle-body').inner_text()
                initial = region.evaluate('(el) => ({height: el.clientHeight, content: el.scrollHeight})')
                region.evaluate('(el) => { el.scrollTop = el.scrollHeight; el.scrollLeft = el.scrollWidth; }')
                page.screenshot(path=str(out / f'{width}-scrolled.png'))
                if phase == 'after':
                    assert initial['height'] <= 384 and initial['content'] > initial['height'], initial
                    assert region.get_attribute('tabindex') == '0'
                    assert region.get_attribute('role') == 'region'
                    assert region.get_attribute('aria-label')
                    assert page.locator('#angle-body').inner_text() == values
                    assert page.locator('#angle-body tr').count() == rows
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    bounds = region.bounding_box()
                    header = page.locator('#angle-table thead th').last.bounding_box()
                    first = page.locator('#angle-table thead th').first.bounding_box()
                    assert abs(header['y'] - bounds['y']) <= 2, (header, bounds)
                    assert abs(first['x'] - bounds['x']) <= 2, (first, bounds)
                    page.keyboard.press('Tab')
                    region.focus()
                    assert region.evaluate('(el) => el === document.activeElement')
                    assert region.evaluate('(el) => getComputedStyle(el).outlineStyle') == 'solid'
                    region.evaluate('(el) => el.scrollTop = 0')
                    page.keyboard.press('ArrowDown')
                    page.wait_for_timeout(200)
                    assert region.evaluate('(el) => el.scrollTop') > 0
                    page.locator('#angle-body .link-button').last.focus()
                    last = page.locator('#angle-body .link-button').last.bounding_box()
                    bounds = region.bounding_box()
                    assert last['y'] >= bounds['y'] + header['height'] - 1
                    assert last['y'] + last['height'] <= bounds['y'] + bounds['height'] + 1
                    page.screenshot(path=str(out / f'{width}-keyboard.png'))
                assert not errors, errors
                evidence.append({'width': width, 'viewport_height': height, 'region_height': initial['height'], 'scroll_height': initial['content'], 'rows': rows, 'page_errors': errors})
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(f'PASS {phase}: five Chromium viewports; matched library captures' + ('; sticky context, local scrolling, keyboard access and unchanged rows' if phase == 'after' else ''))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
