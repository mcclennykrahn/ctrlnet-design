"""Matched Chromium evidence for point-library numeric column headings."""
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
                    css = subprocess.check_output(['git', 'show', '7ec1193:src/ctrlnet/webmap/static/thesis.css'], text=True)
                    page.route('**/thesis.css*', lambda route: route.fulfill(body=css, content_type='text/css'))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelectorAll('#point-body tr').length === 9")
                page.wait_for_timeout(1000)
                page.locator('#engineering-panel').evaluate('(el) => el.open = false')
                region = page.locator('.point-library-scroll')
                region.scroll_into_view_if_needed()
                values = page.locator('#point-body').inner_text()
                for position in ('left', 'right'):
                    region.evaluate('(el, end) => el.scrollLeft = end ? el.scrollWidth : 0', position == 'right')
                    page.screenshot(path=str(out / f'{width}-{position}.png'))
                    columns = page.locator('#point-table thead th').evaluate_all("els => els.map(el => ({text: el.textContent, align: getComputedStyle(el).textAlign}))")
                    if phase == 'after':
                        assert all(columns[i]['align'] == 'right' for i in range(1, 5)), columns
                        assert columns[5]['align'] == 'left', columns
                        assert page.locator('#point-body').inner_text() == values
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    evidence.append(dict(width=width, height=height, position=position, columns=columns))
                page.locator('#calculate').click()
                page.wait_for_selector('#result-box:not(.hidden)')
                assert page.locator('#result-qxx').inner_text().startswith('0.6502')
                assert page.locator('#denom-body tr').count() == 17
                assert not errors, errors
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + '\n')
        print(f'PASS {phase}: coordinate headings, both scroll ends, three viewports; sample calculation unchanged')
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
