"""Matched Chromium evidence for observation keyboard tracking."""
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
                    css = subprocess.check_output(['git', 'show', '8776c69:src/ctrlnet/webmap/static/thesis.css'], text=True)
                    page.route('**/thesis.css*', lambda route: route.fulfill(body=css, content_type='text/css'))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelectorAll('#point-body tr').length === 9")
                page.wait_for_timeout(1000)
                page.locator('#engineering-panel').evaluate('(el) => el.open = false')
                for kind in ('edge', 'angle'):
                    region = page.locator(f'#observed-{kind}-list')
                    page.locator('.check-list').evaluate_all('els => els.forEach(el => el.scrollTop = 0)')
                    region.scroll_into_view_if_needed()
                    region.evaluate('el => el.scrollTop = 0')
                    region.locator('input').first.focus()
                    page.keyboard.press('Tab')
                    page.mouse.move(0, 0)
                    page.screenshot(path=str(out / f'{width}-{kind}.png'))
                    metrics = region.evaluate("""el => ({height: el.clientHeight, scrollHeight: el.scrollHeight,
                        visibleRows: [...el.querySelectorAll('label')].filter(row => {
                            const r = row.getBoundingClientRect(), box = el.getBoundingClientRect();
                            return r.top >= box.top && r.bottom <= box.bottom;
                        }).length, checked: el.querySelectorAll('input:checked').length})""")
                    if phase == 'after':
                        assert metrics['visibleRows'] >= (4 if height >= 800 else 2), metrics
                        assert metrics['height'] <= 244, metrics
                        focused_row = region.locator('label').nth(1)
                        assert focused_row.evaluate('el => getComputedStyle(el).boxShadow') != 'none'
                        first_color = region.locator('label').first.evaluate('el => getComputedStyle(el).backgroundColor')
                        assert focused_row.evaluate('el => getComputedStyle(el).backgroundColor') != first_color
                        page.keyboard.press('Tab')
                        assert region.locator('input').nth(2).evaluate('el => el === document.activeElement')
                        assert focused_row.evaluate('el => getComputedStyle(el).boxShadow') == 'none'
                        assert region.locator('label').nth(2).evaluate('el => getComputedStyle(el).boxShadow') != 'none'
                        control = region.locator('input').last
                        control.focus()
                        assert control.evaluate('el => el === document.activeElement')
                        assert region.evaluate('el => el.scrollTop > 0')
                        original = control.is_checked()
                        page.keyboard.press('Space')
                        page.wait_for_timeout(500)
                        assert control.is_checked() != original
                        control.focus()
                        page.keyboard.press('Space')
                        page.wait_for_timeout(500)
                        assert control.is_checked() == original
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    evidence.append(dict(width=width, viewport_height=height, kind=kind, **metrics))
                page.locator('#calculate').click()
                page.wait_for_selector('#result-box:not(.hidden)')
                assert page.locator('#result-qxx').inner_text().startswith('0.6502')
                assert page.locator('#denom-body tr').count() == 17
                assert not errors, errors
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + '\n')
        print(f'PASS {phase}: observation keyboard tracking screenshots, three viewports; sample calculation unchanged; keyboard checks after only')
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
