"""Focused HTTP + Chromium selected line deletion and restart check."""
import json
import os
from pathlib import Path
import subprocess
import sys
from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = Path(os.environ.get('SCENARIO_ARTIFACTS', '/workspace/ctrlnet-v08/cn_post_v08_selected_line_delete'))


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    env = isolated_environment()
    base = f'http://127.0.0.1:{_free_port()}'

    def start():
        proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--host', '127.0.0.1', '--port', base.rsplit(':', 1)[1], '--log-level', 'error'], cwd=ROOT, env=env)
        _wait_server(base+'/api/health')
        return proc

    proc = start()
    try:
        with sync_playwright() as p:
            options = {'args': ['--no-sandbox']}
            if chrome_executable():
                options['executable_path'] = chrome_executable()
            browser = p.chromium.launch(**options)
            page = browser.new_page(viewport={'width': 1600, 'height': 1200})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('dialog', lambda d: d.accept())
            page.goto(base+'/thesis', wait_until='networkidle')

            def request(method, path, data=None):
                r = getattr(page.request, method)(base+path, **({'data': data} if data is not None else {}))
                assert r.ok, r.text()
                return r.json()

            initial = request('post', '/api/thesis/examples/1', {})
            initial['network']['observed_edges'] = []
            initial['network']['added_edges'] = []
            for line in initial['lines']:
                for field in ('from_name', 'to_name', 'status'):
                    line.pop(field, None)
            # Import intentionally drops the example's measured line overrides.
            initial = request('post', '/api/thesis/import/json', initial)
            removed = initial['lines'][-1]
            selection_key = os.environ.get('SELECTED_LINE_KEY', 'observed_edges')
            assert selection_key in ('observed_edges', 'added_edges')
            initial = request('post', '/api/thesis/network', {selection_key: [removed['id']]})
            assert removed['id'] in initial['network'][selection_key]
            root = request('post', '/api/engineering/save', {'name': 'base'})
            from ctrlnet import store
            pt = next(pt for pt in initial['points'] if not pt['fixed'])
            deleted = request('delete', '/api/thesis/lines/'+removed['id'])
            left = request('post', '/api/engineering/save', dict(name='line deletion', project_id=root['project_id'], parent_snapshot=root['snapshot_id']))
            request('post', '/api/engineering/open/'+root['scenario_id'], {})
            moved = request('patch', '/api/thesis/points/'+pt['id'],
                            dict(lon=pt['lon']+.00001, lat=pt['lat']+.00001))
            expected_point = next(x for x in moved['points'] if x['id'] == pt['id'])
            right = request('post', '/api/engineering/save', dict(name='coordinates', project_id=root['project_id'], parent_snapshot=root['snapshot_id']))
            branches = [left, right]
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 3')
            page.select_option('#engineering-scenario', branches[0]['scenario_id'])
            page.select_option('#engineering-candidate', branches[1]['scenario_id'])
            with page.expect_response(lambda r: '/merge/preview?' in r.url) as response:
                page.click('#engineering-merge-preview')
            assert response.value.json()['conflicts'] == []
            page.fill('#engineering-name', 'line deletion and coordinates')
            with page.expect_response(lambda r: r.url.endswith('/api/engineering/merge')) as response:
                page.click('#engineering-merge')
            assert response.value.ok, response.value.text()
            merged = response.value.json()
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 4')
            page.screenshot(path=str(ARTIFACTS/'line_delete_merge.png'))
            proc.terminate(); proc.wait(timeout=10)
            proc = start()
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 4')
            page.select_option('#engineering-scenario', merged['scenario_id'])
            with page.expect_navigation(wait_until='networkidle'):
                page.click('#engineering-open')
            actual = request('get', '/api/thesis/state')
            assert next(x for x in actual['points'] if x['id'] == pt['id']) == expected_point
            assert [x['id'] for x in actual['lines']] == [x['id'] for x in deleted['lines']]
            assert removed['id'] not in {x['id'] for x in actual['lines']}
            assert actual['seq']['line'] == initial['seq']['line']
            saved = store.get_scenario(env['CTRLNET_THESIS_DB'], merged['scenario_id'])
            assert removed['id'] not in actual['network']['observed_edges']
            assert removed['id'] not in actual['network']['added_edges']
            selected = set(actual['network']['observed_edges'] + actual['network']['added_edges'])
            assert sum(o['kind'] == 'distance' for o in saved['observations']) == len(selected)
            assert saved['metadata']['merge_parents'] == [left['scenario_id'], right['scenario_id']]
            next_state = request('post', '/api/thesis/lines', {'from': removed['from'], 'to': removed['to']})
            assert next_state['lines'][-1]['id'] not in {x['id'] for x in initial['lines']}
            assert not errors, errors
            result = dict(ok=True, selection_key=selection_key, checks=['HTTP line deletion and coordinates', 'Chromium conflict-free preview and merge', 'restart/reopen retains deletion, coordinates, target order and dual parents', 'fresh line allocation', 'no page errors'])
            (ARTIFACTS/'e2e.json').write_text(json.dumps(result, indent=2)+'\n')
            print(json.dumps(result))
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


if __name__ == '__main__':
    main()
