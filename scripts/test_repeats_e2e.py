"""Chromium: 往返 / 对向 / 重复观测 panel on the dashboard, the report links, and the neutral editor's design panel.

Project: A, B fixed (planar and height), C free.  Distances A–C measured out and back (+ B–C once), levelling A–C out and back
(+ B–C once).  Default run: no repeats handling.  Mean mode (ρ = 0.3, 四等 levelling limit): fewer observation rows, the panel table,
the Markdown report section, the report link carries the same settings, and 「识别往返/对向」 is statistics only.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_browser import chrome_executable
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from ctrlnet.store import save_project  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-repeats'))
out.mkdir(parents=True, exist_ok=True)

PTS = [{'name': 'A', 'E': 0, 'N': 0, 'fixed': True, 'elevation_m': 100.0, 'metadata': {'fixed_h': True}},
       {'name': 'B', 'E': 1000, 'N': 0, 'fixed': True, 'elevation_m': 110.0, 'metadata': {'fixed_h': True}},
       {'name': 'C', 'E': 500, 'N': 800, 'fixed': False, 'elevation_m': 105.0, 'metadata': {}}]
OBS = [
    {'id': 'd1', 'type': 'distance', 'from': 'A', 'to': 'C', 'value_m': 943.398, 'a_m': 0.003, 'b_ppm': 5},
    {'id': 'd2', 'type': 'distance', 'from': 'C', 'to': 'A', 'value_m': 943.402, 'a_m': 0.003, 'b_ppm': 5},
    {'id': 'd3', 'type': 'distance', 'from': 'B', 'to': 'C', 'value_m': 943.395, 'a_m': 0.003, 'b_ppm': 5},
    {'id': 'l1', 'type': 'leveling', 'from': 'A', 'to': 'C', 'value_m': 5.0021, 'length_km': 1.0, 'sigma_mm': 2.0},
    {'id': 'l2', 'type': 'leveling', 'from': 'C', 'to': 'A', 'value_m': -5.0030, 'length_km': 1.0, 'sigma_mm': 2.0},
    {'id': 'l3', 'type': 'leveling', 'from': 'B', 'to': 'C', 'value_m': -4.9988, 'length_km': 1.0, 'sigma_mm': 2.0},
]


def run_dashboard():
    env = isolated_environment()
    env['PYTHONPATH'] = str(ROOT / 'src')
    db = Path(env['CTRLNET_DB'])
    for suffix in ('', '-wal', '-shm'):
        Path(str(db) + suffix).unlink(missing_ok=True)  # replace the copied demo project, as create_project(overwrite) does
    save_project(db, {'name': 'repeats', 'points': PTS, 'observations': OBS})
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--port', str(port),
                               '--log-level', 'error'], env=env)
    res = {}
    try:
        _wait_server(base + '/api/health')
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base + '/', wait_until='networkidle')
            page.wait_for_function('window.ctrlnetReady')
            page.locator('#measured-panel').scroll_into_view_if_needed()

            def run():
                page.evaluate('window.ctrlnetMeasured = null')
                page.click('#measured-run')
                page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
                return page.evaluate('window.ctrlnetMeasured')

            plain = run()
            assert 'repeats' not in plain and page.is_hidden('#measured-repeats-detail')
            n_plain = plain['n_observations']
            page.select_option('#measured-repeats', 'mean')
            page.fill('#measured-repeats-rho', '0.3')
            page.select_option('#measured-repeats-lev', '4')
            mean = run()
            rep = mean['repeats']
            assert rep['mode'] == 'mean' and rep['settings']['correlation'] == 0.3 and rep['n_groups'] == 2, rep
            assert mean['n_observations'] < n_plain, (mean['n_observations'], n_plain)
            assert page.is_visible('#measured-repeats-detail')
            text = page.inner_text('#measured-repeats-detail')
            assert '取均值后入平差' in text and '合格' in text and '未设限差' in text, text
            assert page.locator('#measured-repeats-detail tr[data-group]').count() >= 2
            # the Markdown download and the report link carry the same settings
            md = page.request.get(base + page.get_attribute('#measured-md', 'href'))
            assert md.ok and '往返 / 对向 / 重复观测' in md.text() and '取均值入平差' in md.text()
            rl = page.get_attribute('#report-md', 'href')
            assert 'repeats=' in rl, rl
            report = page.request.get(base + rl)
            assert report.ok and '--measured-repeats mean' in report.text() and '往返 / 对向 / 重复观测' in report.text()
            # HTML full-report download must use the same measured policy too.
            html_url = page.get_attribute('#report-html', 'href')
            assert 'repeats=' in html_url, html_url
            html_report = page.request.get(base + html_url)
            assert html_report.ok and '--measured-repeats mean' in html_report.text()
            assert '往返 / 对向 / 重复观测' in html_report.text()
            report_page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            report_page.set_content(html_report.text(), wait_until='load')
            report_page.get_by_text('往返 / 对向 / 重复观测', exact=False).last.scroll_into_view_if_needed()
            report_page.screenshot(path=str(out / 'html_report_repeats.png'))
            report_page.close()
            # statistics only
            page.click('#measured-repeats-run')
            page.wait_for_function('document.querySelector("#measured-repeats-detail").innerText.includes("仅识别统计")')
            res['groups'] = page.locator('#measured-repeats-detail tr[data-group]').count()
            page.locator('#measured-result').screenshot(path=str(out / 'repeats_mean.png'))
            # off again: default result, no section
            page.select_option('#measured-repeats', '')
            again = run()
            assert 'repeats' not in again and again['n_observations'] == n_plain and page.is_hidden('#measured-repeats-detail')
            assert 'repeats=' not in page.get_attribute('#report-md', 'href')
            assert not errors, errors
            # neutral editor: the design panel exists, opens, and the thesis page has none
            page.goto(base + '/editor', wait_until='networkidle')
            assert page.locator('#repeats-box').count() == 1
            page.click('#repeats-box > summary')
            page.wait_for_timeout(300)
            assert page.locator('#repeats-status').inner_text() == '' and not errors, errors
            res['n_plain'], res['n_mean'] = n_plain, mean['n_observations']
            browser.close()
        return res
    finally:
        server.terminate()
        server.wait(timeout=10)


r = run_dashboard()
print(f"PASS repeats panel: mean mode {r['n_plain']} → {r['n_mean']} observation rows, {r['groups']} groups listed, "
      "Markdown and report link carry the settings, statistics-only button, off again = default, editor panel opens")
