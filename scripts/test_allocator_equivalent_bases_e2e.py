"""Focused Chromium allocator-equivalent base field choices and restart check."""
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
ARTIFACTS = Path(os.environ.get('SCENARIO_ARTIFACTS', '/workspace/ctrlnet-v08/cn_post_v08_allocator_equivalent_bases'))


def main(reorder_bases=False):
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
            # Normalize the import format before branching; later import edits
            # only the editor title, preserving projection and measurement flags.
            initial = request('post', '/api/thesis/import/json', initial)
            root = request('post', '/api/engineering/save', {'name': 'root'})
            def save(name, parent):
                return request('post', '/api/engineering/save', dict(name=name, project_id=root['project_id'], parent_snapshot=parent['snapshot_id']))
            def merge(name, target, source):
                plan = request('get', '/api/engineering/merge/preview?target='+target['scenario_id']+'&source='+source['scenario_id'])
                assert plan['conflicts'] == []
                return request('post', '/api/engineering/merge', dict(plan, name=name, resolutions={}))
            def consume(count):
                for _ in range(count):
                    added = request('post', '/api/thesis/points', dict(lon=117.2, lat=30.2))
                    request('delete', '/api/thesis/points/'+added['points'][-1]['id'])
            consume(4)
            a = save('a', root)
            from ctrlnet import store
            authored_base = store.get_scenario(env['CTRLNET_THESIS_DB'], a['scenario_id'])['metadata']['thesis_state']
            request('post', '/api/engineering/open/'+root['scenario_id'], {})
            consume(7)
            if reorder_bases:
                state = json.loads(json.dumps(authored_base))
                for key in ('points', 'lines', 'angles'):
                    state[key].reverse()
                request('post', '/api/thesis/import/json', state)
            b = save('b', root)
            base_states = [authored_base, store.get_scenario(env['CTRLNET_THESIS_DB'], b['scenario_id'])['metadata']['thesis_state']]
            expected_seq = {key: max(state['seq'][key] for state in base_states)
                            for key in ('point', 'line', 'angle')}
            if reorder_bases:
                from ctrlnet.webmap.scenario_tree import _same_base
                other_base = store.get_scenario(env['CTRLNET_THESIS_DB'], b['scenario_id'])['metadata']['thesis_state']
                comparison = json.loads(json.dumps([authored_base, other_base]))
                for value in comparison:
                    for counter in ('point', 'line', 'angle'):
                        value['seq'][counter] = 0
                if not _same_base('topology', *comparison):
                    (ARTIFACTS/'fixture_bases.json').write_text(json.dumps(comparison, indent=2))
                    raise AssertionError('fixture changed authored fields beyond order')
            left = merge('left', a, b)
            right = merge('right', b, a)
            bases = sorted([a['scenario_id'], b['scenario_id']])
            expected_points = {}
            children = []
            for i, parent in enumerate((left, right)):
                request('post', '/api/engineering/open/'+parent['scenario_id'], {})
                pt = initial['points'][i]
                state = request('patch', '/api/thesis/points/'+pt['id'], dict(lon=pt['lon']+.00003, lat=pt['lat']+.00001))
                expected_points[pt['id']] = next(x for x in state['points'] if x['id'] == pt['id'])
                state['name'] = 'Merged editor title '+str(i)
                # JSON roundtrip rebuilds counters below both ancestor maxima.
                request('post', '/api/thesis/import/json', state)
                children.append(save('edit '+str(i), parent))
            left, right = children
            request('post', '/api/engineering/open/'+left['scenario_id'], {})
            target_order = request('get', '/api/thesis/state')
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 7')
            page.select_option('#engineering-scenario', left['scenario_id'])
            page.select_option('#engineering-candidate', right['scenario_id'])
            with page.expect_response(lambda r: '/merge/preview?' in r.url) as response:
                page.click('#engineering-merge-preview')
            plan = response.value.json()
            assert plan['conflicts'] == ['title'] and plan['bases'] == bases, plan
            assert plan['differing_base_units'] == []
            page.select_option('[data-unit=title]', 'source')
            page.fill('#engineering-name', 'equivalent bases')
            with page.expect_response(lambda r: r.url.endswith('/api/engineering/merge')) as response:
                page.click('#engineering-merge')
            assert response.value.ok, response.value.text()
            merged = response.value.json()
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 8')
            page.screenshot(path=str(ARTIFACTS/'allocator_equivalent_bases.png'))
            proc.terminate(); proc.wait(timeout=10)
            proc = start()
            page.reload(wait_until='networkidle')
            page.wait_for_function('document.querySelectorAll("#engineering-scenario option").length === 8')
            page.select_option('#engineering-scenario', merged['scenario_id'])
            with page.expect_navigation(wait_until='networkidle'):
                page.click('#engineering-open', no_wait_after=True)
            actual = request('get', '/api/thesis/state')
            for pid, point in expected_points.items():
                assert next(x for x in actual['points'] if x['id'] == pid) == point
            from ctrlnet import store
            saved = store.get_scenario(env['CTRLNET_THESIS_DB'], merged['scenario_id'])
            assert saved['metadata']['merge_bases'] == bases
            assert saved['metadata']['merge_resolutions'] == {'title':'source'}
            assert saved['metadata']['merge_parents'] == [left['scenario_id'], right['scenario_id']]
            assert actual['name'] == 'Merged editor title 1'
            assert saved['name'] == 'equivalent bases'
            assert actual['seq'] == expected_seq
            for key in ('points', 'lines', 'angles'):
                assert [x['id'] for x in actual[key]] == [x['id'] for x in target_order[key]]
            assert ' + '.join(bases) in page.locator('#engineering-tree').inner_text()
            allocated = request('post', '/api/thesis/points', dict(lon=117.3, lat=30.3))
            assert allocated['points'][-1]['id'] == 'p'+str(expected_seq['point']+1)
            assert not errors, errors
            result = dict(ok=True, reordered_bases=reorder_bases, checks=['authored-equivalent ancestor differences with divergent reset tips and title choice', 'Chromium field merge and independent title choice', 'restart/reopen retains independent geometry, order, allocators and provenance', 'fresh point allocation exceeds every best-base counter', 'tree displays both bases', 'no page errors'])
            (ARTIFACTS/'e2e.json').write_text(json.dumps(result, indent=2)+'\n')
            print(json.dumps(result))
            browser.close()
    finally:
        proc.terminate(); proc.wait(timeout=10)


if __name__ == '__main__':
    main()
