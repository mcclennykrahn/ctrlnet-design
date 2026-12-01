"""Chromium popup typography, containment, close and value parity evidence."""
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
    root = Path(os.environ['VISUAL_ARTIFACTS'])
    out = root / phase
    out.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{_free_port()}'
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', base.rsplit(':', 1)[1], '--log-level', 'error'], env=isolated_environment())
    results = []
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            for width in (1440, 1121, 1024, 390, 320):
                page = browser.new_page(viewport={'width': width, 'height': 640 if width == 320 else 740 if width == 390 else 1000})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                if phase == 'before':
                    page.route('**/static/style.css', lambda route: route.fulfill(path=root / 'baseline.css', content_type='text/css'))
                page.goto(base)
                page.wait_for_function('window.ctrlnetReady === true')
                page.wait_for_function("getComputedStyle(document.querySelector('#loading')).opacity === '0'")
                for kind in ('points', 'observations'):
                    # Open an actual bound feature at canvas center for repeatable geometry.
                    page.evaluate('''kind => {
                        const app = window.ctrlnetApp;
                        const layer = app.state.groups[kind].getLayers()[0];
                        const center = layer.getLatLng ? layer.getLatLng() : layer.getBounds().getCenter();
                        app.map.panTo(center, {animate: false});
                        layer.openPopup(center);
                    }''', kind)
                    popup = page.locator('#map .leaflet-popup')
                    popup.wait_for()
                    page.wait_for_timeout(400)
                    popup.scroll_into_view_if_needed()
                    page.screenshot(path=str(out / f'{width}-{kind}.png'))
                    values = popup.locator('.kv > span').all_text_contents()
                    assert len(values) >= 8 and len(values) % 2 == 0
                    if phase == 'after':
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        assert popup.locator('.leaflet-popup-content').evaluate('e => e.scrollWidth <= e.clientWidth')
                        box = popup.bounding_box()
                        assert box['x'] >= 0 and box['x'] + box['width'] <= width + 1, box
                        canvas = page.locator('#map').bounding_box()
                        assert box['y'] >= canvas['y'] - 1 and box['y'] + box['height'] <= canvas['y'] + canvas['height'] + 1, (box, canvas)
                        assert popup.locator('.kv').evaluate('e => getComputedStyle(e).fontSize') == '12px'
                        close = popup.locator('.leaflet-popup-close-button')
                        b = close.bounding_box()
                        assert b['width'] >= 44 and b['height'] >= 44
                        title = popup.locator('h3').bounding_box()
                        assert title['x'] + title['width'] <= b['x'] + 1
                        close.focus()
                        page.keyboard.press('Enter')
                    else:
                        popup.locator('.leaflet-popup-close-button').click()
                    popup.wait_for(state="detached")
                    assert not errors, errors
                    results.append({'width': width, 'kind': kind, 'values': values, 'errors': errors})
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
        if phase == 'after':
            assert results == json.loads((root / 'before/evidence.json').read_text()), 'Popup values changed'
        print(f'PASS {phase}: five widths, point/observation popups, close interaction' + (', containment and value parity' if phase == 'after' else ''))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
