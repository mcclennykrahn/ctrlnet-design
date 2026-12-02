"""Chromium check for multi-project management: dashboard panel (/api/library) and neutral editor panel (/api/editor/projects).

Dashboard: list with metadata, search, sort, create+open (page really serves the new project), copy, rename, archive with
confirmation (cancel keeps it), restore, permanent delete needing the typed name, recents. Editor: save two named projects,
copy / rename / archive / restore / purge from the panel. Also asserts: no page errors, no external requests, the
demo project file's rows are untouched, and the thesis page still has no management panel.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp(prefix='ctrlnet-projlib-'))
project = tmp / 'demo.sqlite'
shutil.copy(ROOT / 'data/sample/demo_project.sqlite', project)
library = tmp / 'library'
env = dict(os.environ, CTRLNET_THESIS_DB=str(tmp / 'thesis.sqlite'), CTRLNET_EDITOR_DB=str(tmp / 'editor.sqlite'))
env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
port = _free_port()
base = f'http://127.0.0.1:{port}'


def counts(path):
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        return tuple(conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('points', 'observations', 'scenarios'))
    finally:
        conn.close()


before = counts(project)
server = subprocess.Popen([sys.executable, '-m', 'ctrlnet.webmap', '--project', str(project), '--library', str(library),
                           '--port', str(port), '--log-level', 'error'], env=env, cwd=tmp)
try:
    _wait_server(base + '/api/health')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors, external, dialogs = [], [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda r: external.append(r.url) if not r.url.startswith((base, 'data:', 'blob:')) and 'tile' not in r.url else None)
        answers = []

        def on_dialog(d):
            dialogs.append((d.type, d.message))
            if d.type == 'prompt':
                d.accept(answers.pop(0) if answers else '')
            else:
                d.accept() if confirm_ok[0] else d.dismiss()
        confirm_ok = [True]
        page.on('dialog', on_dialog)

        def rows():
            return page.locator('#project-manager .pm-list tr:not(:has(.pm-empty))')

        def row(name):
            return page.locator('#project-manager .pm-list tr', has=page.locator('.pm-name', has_text=name)).first

        def wait_status(text):
            try:
                page.wait_for_function("t => document.querySelector('#project-manager .pm-status').textContent.includes(t)", arg=text, timeout=8000)
            except Exception:
                raise AssertionError(f"status {page.inner_text('#project-manager .pm-status')!r} (wanted {text!r}); dialogs={dialogs}")

        # ---- dashboard
        page.goto(base + '/', wait_until='networkidle')
        page.locator('#project-manager > summary').click()
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length >= 1 && !document.querySelector('#project-manager .pm-list .pm-empty')")
        assert rows().count() == 1
        first = rows().first
        assert '（当前）' in first.locator('.pm-name').inner_text() and '（库外）' in first.locator('.pm-name').inner_text()
        assert first.locator('button', has_text='归档').count() == 0  # the served outside file cannot be archived
        cells = [c.inner_text() for c in first.locator('td').all()]
        assert cells[1].startswith('EPSG') and cells[2].isdigit() and cells[3].isdigit(), cells
        demo_name = first.locator('.pm-name').inner_text().split('（')[0]
        served_points = page.evaluate("fetch('/api/project').then(r => r.json()).then(p => p.points.length)")
        assert served_points > 0

        # create + open -> page reloads and serves the new empty project
        page.fill('#project-manager .pm-new-name', '站点 甲')
        page.fill('#project-manager .pm-new-crs', 'EPSG:4547')
        with page.expect_navigation():
            page.click('#project-manager .pm-new')
        page.wait_for_load_state('networkidle')
        assert page.evaluate("fetch('/api/project').then(r => r.json()).then(p => p.name)") == '站点 甲'
        page.locator('#project-manager > summary').click()
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 2")
        assert '（当前）' in row('站点 甲').locator('.pm-name').inner_text()
        assert row('站点 甲').locator('td').nth(1).inner_text() == 'EPSG:4547'
        assert page.locator('#project-manager .pm-chip').count() >= 1

        # copy / rename
        answers.append('站点 乙')
        row('站点 甲').locator('button', has_text='复制').click()
        wait_status('已复制')
        assert rows().count() == 3
        answers.append('站点 丙')
        row('站点 乙').locator('button', has_text='重命名').click()
        wait_status('已重命名')
        assert row('站点 丙').count() == 1 and page.locator('#project-manager .pm-name', has_text='站点 乙').count() == 0
        # duplicate name shows the error and changes nothing
        answers.append('站点 甲')
        row('站点 丙').locator('button', has_text='重命名').click()
        wait_status('同名')
        assert row('站点 丙').count() == 1

        # search / sort
        page.fill('#project-manager .pm-q', '丙')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 1")
        page.fill('#project-manager .pm-q', '')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 3")
        page.select_option('#project-manager .pm-sort', 'name')
        page.wait_for_timeout(400)
        names = [n.split('（')[0] for n in page.locator('#project-manager .pm-name').all_inner_texts()]
        assert names == sorted(names, key=str.casefold), names

        # archive: cancel keeps it, confirm moves it to the archive list; restore; purge needs the typed name
        confirm_ok[0] = False
        row('站点 丙').locator('button', has_text='归档').click()
        page.wait_for_timeout(400)
        assert row('站点 丙').count() == 1
        confirm_ok[0] = True
        row('站点 丙').locator('button', has_text='归档').click()
        wait_status('已归档')
        assert row('站点 丙').count() == 0
        assert not (library / '站点-丙.sqlite').exists() and any((library / '.archive').glob('*.sqlite'))
        page.check('#project-manager .pm-archived')
        page.wait_for_function("[...document.querySelectorAll('#project-manager .pm-name')].some(n => n.textContent.includes('站点 丙'))")
        row('站点 丙').locator('button', has_text='恢复').click()
        wait_status('已恢复')
        page.wait_for_function("document.querySelector('#project-manager .pm-list .pm-empty')")
        page.uncheck('#project-manager .pm-archived')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 3")
        row('站点 丙').locator('button', has_text='归档').click()
        wait_status('已归档')
        page.check('#project-manager .pm-archived')
        page.wait_for_function("[...document.querySelectorAll('#project-manager .pm-name')].some(n => n.textContent.includes('站点 丙'))")
        answers.append('不对的名字')
        row('站点 丙').locator('button', has_text='永久删除').click()
        wait_status('确认')
        assert any((library / '.archive').glob('*.sqlite'))
        answers.append('站点 丙')
        row('站点 丙').locator('button', has_text='永久删除').click()
        wait_status('已永久删除')
        assert not any((library / '.archive').glob('*')), list((library / '.archive').glob('*'))

        # open the demo project again from the list; page serves it with its observations
        page.uncheck('#project-manager .pm-archived')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 2")
        with page.expect_navigation():
            row(demo_name).locator('button', has_text='打开').click()
        page.wait_for_load_state('networkidle')
        assert page.evaluate("fetch('/api/project').then(r => r.json()).then(p => p.name)") == demo_name
        got = page.evaluate("fetch('/api/project').then(r => r.json()).then(p => p.points.length)")
        assert got == served_points, (got, served_points)
        page.screenshot(path=str(tmp / 'dashboard.png'))

        # ---- neutral editor
        page.goto(base + '/editor', wait_until='networkidle')
        page.wait_for_selector('.leaflet-container')
        for nm in ('方案一', '方案二'):
            page.fill('#project-name', nm)
            page.click('#save-project')
            page.wait_for_function("n => [...document.querySelectorAll('#project-select option')].some(o => o.value === n)", arg=nm)
        page.locator('#project-manager > summary').click()
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 2 && !document.querySelector('#project-manager .pm-list .pm-empty')")
        answers.append('方案三')
        row('方案一').locator('button', has_text='复制').click()
        wait_status('已复制')
        assert rows().count() == 3
        assert page.locator('#project-select option', has_text='方案三').count() == 1  # the load list stays in sync
        answers.append('方案四')
        row('方案三').locator('button', has_text='重命名').click()
        wait_status('已重命名')
        row('方案四').locator('button', has_text='归档').click()
        wait_status('已归档')
        assert page.locator('#project-select option', has_text='方案四').count() == 0
        page.check('#project-manager .pm-archived')
        page.wait_for_function("[...document.querySelectorAll('#project-manager .pm-name')].some(n => n.textContent.includes('方案四'))")
        row('方案四').locator('button', has_text='恢复').click()
        wait_status('已恢复')
        page.uncheck('#project-manager .pm-archived')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 3")
        page.fill('#project-manager .pm-q', '方案二')
        page.wait_for_function("document.querySelectorAll('#project-manager .pm-list tr').length === 1")
        page.screenshot(path=str(tmp / 'editor.png'))

        # ---- thesis page has no management panel and still loads
        page.goto(base + '/thesis', wait_until='networkidle')
        assert page.locator('#project-manager').count() == 0

        assert not errors, errors
        assert not external, external
        browser.close()
    assert counts(project) == before, (counts(project), before)
    print('project library e2e OK', len(dialogs), 'dialogs')
finally:
    server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
    if os.environ.get('E2E_SHOTS'):
        for shot in tmp.glob('*.png'):
            shutil.copy(shot, Path(os.environ['E2E_SHOTS']) / shot.name)
    shutil.rmtree(tmp, ignore_errors=True)
