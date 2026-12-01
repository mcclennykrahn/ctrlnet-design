"""Chromium evidence for desktop header metrics and responsive header containment."""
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
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app',
                               '--port', base.rsplit(':', 1)[1], '--log-level', 'error'],
                              env=isolated_environment())
    results = []
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            for width in (1440, 1280, 1200, 1121, 1024, 390, 320):
                page = browser.new_page(viewport={'width': width, 'height': 900})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                if phase == 'before':
                    page.route('**/static/style.css', lambda route: route.fulfill(
                        path=Path(os.environ['VISUAL_ARTIFACTS']) / 'baseline.css', content_type='text/css'))
                page.goto(base)
                page.wait_for_function('window.ctrlnetReady === true')
                page.wait_for_function("getComputedStyle(document.querySelector('#loading')).opacity === '0'")
                for scenario in ('initial', 'dem-opt'):
                    if scenario != 'initial':
                        page.select_option('#scenario-select', scenario)
                        page.wait_for_function('window.ctrlnetScenarioReady === "dem-opt"')
                    header = page.locator('#topbar')
                    header.screenshot(path=str(out / f'{width}-{scenario}-header.png'))
                    if scenario == 'initial':
                        page.screenshot(path=str(out / f'{width}-dashboard.png'))
                    metrics = page.locator('.top-stats .stat')
                    assert metrics.count() > 0
                    visible = page.locator('#top-stats').is_visible()
                    assert visible == (width > 1120)
                    values = metrics.all_text_contents()
                    if phase == 'after':
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        # Visible groups must stay inside the header and not overlap.
                        boxes = [page.locator(s).bounding_box() for s in
                                 ('.brand', '#top-stats', '.report-actions', '.offline-badge')]
                        boxes = [b for b in boxes if b]
                        for b in boxes:
                            assert b['x'] >= 0 and b['x'] + b['width'] <= width + 1, b
                        for i, a in enumerate(boxes):
                            for b in boxes[i+1:]:
                                assert (a['x'] + a['width'] <= b['x'] + 1 or b['x'] + b['width'] <= a['x'] + 1
                                        or a['y'] + a['height'] <= b['y'] + 1 or b['y'] + b['height'] <= a['y'] + 1), (a, b)
                        if visible:
                            assert metrics.locator('span').first.evaluate('e => getComputedStyle(e).fontSize') == '11px'
                            group = page.locator('#top-stats').bounding_box()
                            for metric in metrics.all():
                                assert metric.evaluate('e => e.scrollWidth <= e.clientWidth')
                                box = metric.bounding_box()
                                assert box['x'] >= group['x'] and box['x'] + box['width'] <= group['x'] + group['width'] + 1
                    assert not errors, errors
                    results.append({'width': width, 'scenario': scenario, 'visible': visible, 'metrics': values, 'errors': errors})
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
        print(f'PASS {phase}: seven widths, initial and dem-opt metrics, header screenshots' +
              (', containment and no overlapping groups' if phase == 'after' else ''))
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == '__main__':
    main()
