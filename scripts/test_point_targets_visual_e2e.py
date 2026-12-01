"""Responsive Chromium evidence for point-row action target sizes."""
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
    rows = []
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            for width in (1440, 768, 390, 320):
                page = browser.new_page(viewport={'width': width, 'height': 900})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.click('button[data-example="1"]')
                page.wait_for_function("document.querySelectorAll('#point-body tr').length === 9")
                select = page.locator('#point-body .fixed-select').first
                select.scroll_into_view_if_needed()
                select.focus()
                page.locator('#point-table').screenshot(path=str(out / f'{width}-table.png'))
                page.screenshot(path=str(out / f'{width}-context.png'))
                metrics = page.locator('#point-body tr').first.locator('select,button').evaluate_all('els=>els.map(e=>({height:e.getBoundingClientRect().height,width:e.getBoundingClientRect().width}))')
                if phase != 'before':
                    assert all(m['height'] >= 36 and m['width'] >= 44 for m in metrics)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                with page.expect_response(lambda r: '/api/' in r.url and r.request.method == 'PATCH'):
                    select.select_option('unknown' if select.input_value() == 'known' else 'known')
                page.wait_for_load_state('networkidle')
                assert page.locator('#point-body tr').count() == 9
                assert not errors, errors
                rows.append(dict(width=width, controls=metrics))
                page.close()
            browser.close()
        (out / 'metrics.json').write_text(json.dumps(rows, indent=2))
        print(f'PASS {phase}: four widths, point target containment and fixed-state editing')
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
