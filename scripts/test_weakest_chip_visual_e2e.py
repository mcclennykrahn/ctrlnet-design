"""Chromium evidence for weakest-point chip; real sample calculations."""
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
                    css = subprocess.check_output(['git', 'show', '02c8915fd0afdcf9906adb47b922926ad0f0d1a6:src/ctrlnet/webmap/static/thesis.css'], text=True)
                    page.route('**/thesis.css*', lambda route: route.fulfill(body=css, content_type='text/css'))
                page.goto(base + '/thesis', wait_until='networkidle')
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelectorAll('#point-body tr').length === 9")
                page.wait_for_function("!document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                page.locator('#calculate').click()
                page.wait_for_selector('#result-box:not(.hidden)')
                page.wait_for_function("!document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                assert page.locator('#result-qxx').inner_text().startswith('0.6502')
                assert page.locator('#denom-body tr').count() == 17
                assert page.locator('.denom-pass').count() == 17
                badge = page.locator('#result-badge')
                assert 'fail' not in (badge.get_attribute('class') or '')
                badge.scroll_into_view_if_needed()
                covariance = page.locator('#result-qxx, #result-qyy')
                assert covariance.count() == 2
                for metric in covariance.all():
                    style = metric.evaluate('el => getComputedStyle(el).fontFamily')
                    if phase == 'after':
                        assert 'monospace' in style, style
                    assert metric.evaluate('el => el.scrollWidth <= el.clientWidth'), metric.inner_text()
                page.locator('#toast').wait_for(state='hidden')
                page.locator('.result-head').screenshot(path=str(out / f'{width}-header.png'))
                weakest = page.locator('#result-weakest')
                assert weakest.inner_text().startswith('最弱点')
                assert weakest.evaluate('el => el.scrollWidth <= el.clientWidth')
                if phase == 'after':
                    assert weakest.evaluate('el => getComputedStyle(el).borderTopWidth') == '1px'
                    assert weakest.bounding_box()['height'] >= 30
                page.locator('#result-box').screenshot(path=str(out / f'{width}-pass.png'))
                if phase == 'after':
                    assert badge.evaluate('el => getComputedStyle(el).fontSize') == '13px'
                    assert '✓' in badge.evaluate('el => getComputedStyle(el, "::before").content')
                assert page.locator('.denom-pass').first.evaluate('el => getComputedStyle(el).boxShadow') == 'none'
                page.locator('[data-example="1"]').click()
                page.wait_for_function("document.querySelector('#result-box').classList.contains('hidden') && !document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                with page.expect_response(lambda r: '/api/thesis/network' in r.url and r.request.method == 'POST'):
                    page.select_option('#grade-select', '三等')
                page.wait_for_function("!document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                with page.expect_response(lambda r: '/api/thesis/network' in r.url and r.request.method == 'POST'):
                    page.locator('#tolerance-input').fill('0.1')
                    page.locator('#tolerance-input').press('Tab')
                page.wait_for_function("!document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                page.locator('#calculate').click()
                page.wait_for_selector('#result-box:not(.hidden)')
                page.wait_for_function("!document.querySelector('#calculate').disabled && !('wasDisabled' in document.querySelector('#calculate').dataset)")
                table = page.locator('.result-table-wrap')
                counts = {kind: page.locator('.denom-' + kind).count() for kind in ('pass', 'fail')}
                assert counts['fail'] > 0, counts
                assert 'fail' in badge.get_attribute('class')
                if phase == 'after':
                    assert '!' in badge.evaluate('el => getComputedStyle(el, "::before").content')
                    assert badge.evaluate('el => el.getBoundingClientRect().height') >= 30
                first = page.locator('.denom-fail').first
                page.locator('#toast').wait_for(state='hidden')
                first.scroll_into_view_if_needed()
                page.mouse.move(0, 0)
                table.evaluate('el => { el.scrollTop = 96; el.scrollLeft = 48; }')
                page.wait_for_timeout(150)
                header = page.locator('#denom-table thead th').nth(1)
                font_size = first.evaluate('el => getComputedStyle(el).fontSize')
                assert font_size == '13px', font_size
                numeric = page.locator('#denom-body td').nth(2)
                metrics_style = numeric.evaluate('el => ({font: getComputedStyle(el).fontFamily, variant: getComputedStyle(el).fontVariantNumeric, border: getComputedStyle(el).borderLeftWidth})')
                if phase == 'after':
                    assert 'monospace' in metrics_style['font'], metrics_style
                    assert metrics_style['variant'] == 'tabular-nums', metrics_style
                    assert metrics_style['border'] == '1px', metrics_style
                header_shadow = header.evaluate('el => getComputedStyle(el).boxShadow')
                if phase == 'after':
                    assert 'inset' in header_shadow, header_shadow
                    assert page.locator('#denom-table thead th').first.evaluate('el => getComputedStyle(el).boxShadow').count('rgb') == 2
                heading = page.locator('#denom-title')
                heading.scroll_into_view_if_needed()
                heading_style = heading.evaluate('el => ({size: getComputedStyle(el).fontSize, line: getComputedStyle(el).lineHeight, border: getComputedStyle(el).borderLeftWidth})')
                if phase == 'after':
                    assert heading_style == {'size': '13px', 'line': '20.8px', 'border': '3px'}, heading_style
                hint = page.locator('#denom-scroll-hint')
                hint_metrics = hint.evaluate("el => ({visible: getComputedStyle(el).display !== 'none', width: el.parentElement.clientWidth, text: el.textContent})")
                hint_metrics['overflow'] = table.evaluate('el => el.scrollWidth > el.clientWidth')
                if phase == 'after' and hint_metrics['width'] <= 440:
                    assert hint_metrics['visible'], hint_metrics
                    assert hint_metrics['overflow'], hint_metrics
                controls = page.locator('.ellipse-controls')
                controls.scroll_into_view_if_needed()
                scale = page.locator('#ellipse-scale')
                scale.focus()
                if phase == 'after':
                    assert scale.evaluate('el => getComputedStyle(el).outlineStyle') == 'solid'
                    for label in controls.locator('label').all():
                        assert label.bounding_box()['height'] >= 44
                        assert label.evaluate('el => getComputedStyle(el).borderTopWidth') == '1px'
                scale_style = scale.evaluate("el => ({height: el.getBoundingClientRect().height, align: getComputedStyle(el).textAlign, font: getComputedStyle(el).fontFamily})")
                if phase == 'after':
                    assert scale_style['height'] >= 44, scale_style
                    assert scale_style['align'] == 'right', scale_style
                    assert 'monospace' in scale_style['font'], scale_style
                with page.expect_response(lambda r: '/api/thesis/network' in r.url and r.request.method == 'POST'):
                    scale.fill('3000')
                    scale.press('Tab')
                page.wait_for_function("!document.querySelector('#ellipse-scale').disabled")
                assert scale.input_value() == '3000'
                checkbox = page.locator('#show-ellipses')
                if phase == 'after':
                    assert checkbox.bounding_box()['width'] == 20
                    assert checkbox.bounding_box()['height'] == 20
                    assert checkbox.locator('..').evaluate('el => getComputedStyle(el).cursor') == 'pointer'
                for checked in (False, True):
                    with page.expect_response(lambda r: '/api/thesis/network' in r.url and r.request.method == 'POST'):
                        checkbox.locator('..').click()
                    page.wait_for_function("!document.querySelector('#show-ellipses').disabled")
                    assert checkbox.is_checked() == checked
                scale.focus()
                controls.screenshot(path=str(out / f'{width}-controls.png'))
                page.locator('#result-box').screenshot(path=str(out / f'{width}-result.png'))
                table.screenshot(path=str(out / f'{width}-table.png'))
                page.screenshot(path=str(out / f'{width}-context.png'))
                metrics = {'scale_style': scale_style, 'hint': hint_metrics, 'heading_style': heading_style, 'numeric_style': metrics_style, 'font_size': font_size, 'header_shadow': header_shadow, 'scroller_height': table.evaluate('el => el.getBoundingClientRect().height')}
                if phase == 'after':
                    assert abs(metrics['scroller_height'] - max(180, min(height * .32, 300))) <= 1, metrics
                metrics.update(first.evaluate("el => ({background: getComputedStyle(el).backgroundColor, shadow: getComputedStyle(el).boxShadow, value: el.textContent, comparison: el.nextElementSibling.textContent})"))
                if phase == 'after':
                    assert metrics['background'] == 'rgb(251, 235, 234)', metrics
                    assert metrics['shadow'] != 'none', metrics
                    first.hover()
                    assert first.evaluate('el => getComputedStyle(el).backgroundColor') == metrics['background']
                    page.mouse.move(0, 0)
                    assert '<' in metrics['comparison']
                    table.evaluate('el => { el.scrollTop = 0; }')
                    table.focus()
                    page.keyboard.press('End')
                    page.wait_for_function("document.querySelector('.result-table-wrap').scrollTop > 0")
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                evidence.append(dict(width=width, height=height, counts=counts, **metrics))
                assert not errors, errors
                page.close()
            browser.close()
        (out / 'evidence.json').write_text(json.dumps(evidence, indent=2) + '\n')
        print(f'PASS {phase}: weakest-point chip, pass/fail calculations, three Chromium viewports'
              + (' and keyboard scrolling' if phase == 'after' else ''))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == '__main__':
    main()
