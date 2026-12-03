"""Chromium check of the dashboard measured-adjustment panel (demo project, no network)."""
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-measured-panel'))
out.mkdir(parents=True, exist_ok=True)
port = _free_port()
base = f'http://127.0.0.1:{port}'
env = isolated_environment()
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port), '--log-level', 'error'], env=env)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        page.locator('#measured-panel').scroll_into_view_if_needed()
        page.select_option('#measured-robust', 'igg3')
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        data = page.evaluate('window.ctrlnetMeasured')
        rows = page.locator('#measured-obs tr').count()
        assert rows == data['n_observations'], (rows, data['n_observations'])
        status = page.inner_text('#measured-status')
        assert '实测平差完成' in status
        href = page.get_attribute('#measured-md', 'href')
        assert 'format=md' in href
        md = page.request.get(base + href)
        assert md.ok and md.text().startswith('# 实测平差报告')
        default_critical = data['global_test']['critical_value']
        assert data['global_test']['alpha'] == 0.05
        for alpha in ('0.1', '0.01', '0.05'):
            page.select_option('#measured-global-alpha', alpha)
            # Full reports follow the selected policy even before rerunning the panel.
            for fmt in ('html', 'md', 'docx', 'pdf'):
                report_href = page.get_attribute('#report-' + fmt, 'href')
                assert 'global_alpha=' + alpha in report_href, report_href
                assert 'format=' + fmt in report_href
            report_href = page.get_attribute('#report-html', 'href')
            report = page.request.get(base + report_href)
            assert report.ok
            marker = '--measured-global-alpha ' + alpha
            assert (marker in report.text()) if alpha != '0.05' else '--measured-global-alpha' not in report.text()
            if alpha == '0.1':
                report_page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                report_page.set_content(report.text(), wait_until="load")
                report_page.get_by_text('α = 0.1', exact=False).first.scroll_into_view_if_needed()
                report_page.screenshot(path=str(out / 'full-report-global-alpha.png'))
                report_page.close()
            # The current result must retain its actual significance until rerun.
            assert page.evaluate('window.ctrlnetMeasured.global_test.alpha') == data['global_test']['alpha']
            with page.expect_response(lambda r: '/api/adjust/measured?' in r.url and 'format=' not in r.url) as response:
                page.click('#measured-run')
            assert response.value.ok
            page.wait_for_function('!document.querySelector("#measured-run").disabled')
            data = page.evaluate('window.ctrlnetMeasured')
            assert data['global_test']['alpha'] == float(alpha)
            assert data['global_test_initial']['alpha'] == float(alpha)
            assert '整体检验 α' in page.inner_text('#measured-result')
            critical = data['global_test']['critical_value']
            assert (critical < default_critical if alpha == '0.1' else
                    critical > default_critical if alpha == '0.01' else critical == default_critical)
            href = page.get_attribute('#measured-md', 'href')
            assert 'global_alpha=' + alpha in href
            md = page.request.get(base + href)
            assert md.ok and 'α = ' + alpha in md.text()
            if alpha == '0.1':
                page.locator('#measured-global-alpha').scroll_into_view_if_needed()
                page.screenshot(path=str(out / 'measured-global-alpha.png'))
                page.locator('#measured-summary').scroll_into_view_if_needed()
                page.screenshot(path=str(out / 'measured-global-alpha-result.png'))
        page.locator('#measured-panel').screenshot(path=str(out / 'measured-panel.png'))
        assert not errors, errors
        browser.close()
    print(f'PASS measured panel: {rows} observations, sigma0_hat={data["sigma0_hat"]:.3g}, status="{status[:60]}"')
finally:
    server.terminate()
    server.wait()
