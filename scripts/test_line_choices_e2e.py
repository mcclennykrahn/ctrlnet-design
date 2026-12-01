"""Focused real HTTP + Chromium whole-line conflict choices and restart check."""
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
ARTIFACTS = Path(os.environ.get('SCENARIO_ARTIFACTS', '/workspace/ctrlnet-v08/cn_post_v08_line_choices'))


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
            # Import intentionally drops the example's measured line overrides.
            initial = request('post', '/api/thesis/import/json', initial)
            root = request('post', '/api/engineering/save', {'name': 'base'})
            from ctrlnet import store
            from ctrlnet.webmap.project_bridge import editor_records
            import copy
            pt = next(pt for pt in initial['points'] if not pt['fixed'])
            moved = request('patch', '/api/thesis/points/'+pt['id'],
                            dict(lon=pt['lon']+.00001, lat=pt['lat']+.00001))
            expected_point = next(x for x in moved['points'] if x['id'] == pt['id'])
            # No line-override endpoint exists: seed both measured branches via
            # the store, then exercise preview, explicit choice and merge in UI.
            def measured_branch(state, length, name):
                state = copy.deepcopy(state)
                state['lines'][0].update(length=length, _keep_length=True)
                records, observations = editor_records(state)
                return store.save_editor_version(env['CTRLNET_THESIS_DB'],
                    dict(id=root['project_id'], name=name, points=records),
                    dict(name=name, observations=observations, metadata={'thesis_state': state}),
                    parent_snapshot=root['snapshot_id'])
            coordinate = request('post', '/api/engineering/save', dict(name='coordinate seed',
                project_id=root['project_id'], parent_snapshot=root['snapshot_id']))
            internal = store.get_scenario(env['CTRLNET_THESIS_DB'], coordinate['scenario_id'])['metadata']['thesis_state']
            left = measured_branch(internal, 124., 'coordinate and measurement')
            state = store.get_scenario(env['CTRLNET_THESIS_DB'], root['scenario_id'])['metadata']['thesis_state']
            right = measured_branch(state, 123.25, 'measurement')
            key = 'line:' + state['lines'][0]['id']
            branches = [left, right]
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 4')
            page.select_option('#engineering-scenario', branches[0]['scenario_id'])
            page.select_option('#engineering-candidate', branches[1]['scenario_id'])
            with page.expect_response(lambda r: '/merge/preview?' in r.url) as response:
                page.click('#engineering-merge-preview')
            assert response.value.json()['conflicts'] == [key], response.value.json()
            assert '整边' in page.locator('#engineering-conflicts').inner_text()
            page.locator('#engineering-conflicts select').select_option('source')
            page.fill('#engineering-name', 'coordinates and measured length')
            with page.expect_response(lambda r: r.url.endswith('/api/engineering/merge')) as response:
                page.click('#engineering-merge')
            assert response.value.ok, response.value.text()
            merged = response.value.json()
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 5')
            page.screenshot(path=str(ARTIFACTS/'line_choices.png'))
            proc.terminate(); proc.wait(timeout=10)
            proc = start()
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 5')
            page.select_option('#engineering-scenario', merged['scenario_id'])
            with page.expect_navigation(wait_until='networkidle'):
                page.click('#engineering-open')
            actual = request('get', '/api/thesis/state')
            assert next(x for x in actual['points'] if x['id'] == pt['id']) == expected_point
            assert actual['lines'][0]['length'] == 123.25
            saved = store.get_scenario(env['CTRLNET_THESIS_DB'], merged['scenario_id'])
            assert saved['metadata']['thesis_state']['lines'][0]['_keep_length'] is True
            assert saved['metadata']['merge_resolutions'] == {key: 'source'}
            assert not errors, errors
            result = dict(ok=True, checks=['Store-seeded competing measured branches with independent HTTP point edit', 'Chromium whole-line choice and merge', 'restart and UI reopen preserve coordinate and measured override', 'no page errors'])
            (ARTIFACTS/'e2e.json').write_text(json.dumps(result, indent=2)+'\n')
            print(json.dumps(result))
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


if __name__ == '__main__':
    main()
