"""Chromium check: levelling, 3-D GNSS and mixed planar+levelling projects in the dashboard.

Projects are built from the Ghilani & Wolf reference files by ``tests/mixed_fixtures.py`` (the mixed
project is a labelled composite of Examples 16.2 and 12.1).  For each project a real uvicorn server is
started on a free port; the measured panel is run in Chromium and the rendered sections, rows and
numbers are checked against the books.  The levelling project additionally goes through the panel's
observation import with a 40 mm blunder on AB, which Baarda snooping must remove.  A fourth, synthetic
project (UTM 50N, seeded noise, +30 mm on levelling run L34) is run with the combined model (联合 + ζ plane):
the hybrid section, the height-anomaly rows, the grouped rows and the removed blunder are checked.
A fifth project (CGCS2000 3° EPSG:4547, points only — the dashboard must load with zero observations and
explain why there is no precision — then synthetic raw slope distances + zenith angles + directions at
300–900 m) is imported through the panel with “归算至投影面” ticked; the measured panel must then reproduce
the true grid coordinates (< 1 mm) and the Markdown report must carry the reduction section; on the same
page the Helmert block estimates CF seven parameters from seeded common points (3 mm noise) and previews them
on the project, then (H3 + 80 mm, σ_t 3 mm, σ_s 1 mm) the symmetric adjustment with data snooping must remove
exactly H3.
"""
import json
import math
import re
import shutil
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from e2e_browser import chrome_executable
from test_thesis_e2e import _free_port, _wait_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from mixed_fixtures import US_FT, build, build_hybrid, hyb_plane_grid  # noqa: E402
from ctrlnet.geoidgrid import write_gtx  # noqa: E402

out = Path(os.environ.get('VISUAL_ARTIFACTS', '/tmp/ctrlnet-network-projects'))
out.mkdir(parents=True, exist_ok=True)
summary = {}


def run_panel(page, base):
    page.goto(base + '/', wait_until='networkidle')
    page.wait_for_function('window.ctrlnetReady')
    page.locator('#measured-panel').scroll_into_view_if_needed()
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    return page.evaluate('window.ctrlnetMeasured')


def run_hybrid(page, base):
    page.goto(base + '/', wait_until='networkidle')
    page.wait_for_function('window.ctrlnetReady')
    page.locator('#measured-panel').scroll_into_view_if_needed()
    page.select_option('#measured-model', 'hybrid')
    page.select_option('#measured-zeta', 'plane')
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    return page.evaluate('window.ctrlnetMeasured')


def _ell_sets(data):
    if data.get('network_type') == 'hybrid':
        return [data['ellipses']]
    top = [data['ellipses']] if data.get('ellipses') and ('planar' in (data.get('network_types') or ['planar'])
                                                          or data.get('mode') == 'design') else []
    return top + [c['ellipses'] for c in data.get('components') or [] if c.get('ellipses')]


def _pick_conf(page, value):
    """Pick the panel confidence; the dashboard design overlay reloads and the panel's source re-runs."""
    page.evaluate('window.ctrlnetDesignLevelReady = false')
    page.select_option('#measured-confidence', value)
    page.wait_for_function('window.ctrlnetDesignLevelReady === true', timeout=120000)


def _dashboard_overlay(page):
    """Drawn design ellipses of the main dashboard map: properties, popup text, polygon reach from its centre."""
    return page.evaluate("""() => {
        const out = {level: window.ctrlnetDesignLevel, legend: document.querySelector('#legend-ellipse-label').textContent,
                     layer: document.querySelector('#lyr-ellipses-label').textContent, features: []};
        if (window.ctrlnetDesignEllipses) window.ctrlnetDesignEllipses.eachLayer(l => {
          const p = l.feature.properties, ring = l.getLatLngs()[0];
          const c = ring.reduce((s, v) => [s[0] + v.lat / ring.length, s[1] + v.lng / ring.length], [0, 0]);
          const reach = Math.max(...ring.map(v => Math.hypot(v.lat - c[0], v.lng - c[1])));
          const pop = l.getPopup() ? l.getPopup().getContent() : '';
          out.features.push({name: p.name, a_mm: p.a_mm, b_mm: p.b_mm, confidence: p.confidence, scale: p.scale, reach, popup: String(pop)});
        });
        out.features.sort((x, y) => x.name < y.name ? -1 : 1);
        return out; }""")


def check_dashboard_level(page, before):
    """Main dashboard design overlay at 99 %: a-priori (σ0 = 1) design ellipses rescale by √χ²(0.01;2)/√χ²(0.05;2),
    popups / legend / layer list read 99 %, and the drawn polygons grow by the same ratio."""
    from math import sqrt
    from scipy.stats import chi2
    ratio = sqrt(chi2.isf(0.01, 2)) / sqrt(chi2.isf(0.05, 2))
    after = _dashboard_overlay(page)
    assert before['level'] in (None, 0.95) and after['level'] == 0.99, (before['level'], after['level'])
    assert after['legend'] == '99% 椭圆' and after['layer'].startswith('99% '), after
    assert [f['name'] for f in after['features']] == [f['name'] for f in before['features']]
    for b, a in zip(before['features'], after['features']):
        assert a['confidence'] == 0.99 and '99% 误差椭圆' in a['popup'], a
        assert abs(a['a_mm'] - b['a_mm'] * ratio) < 2e-3 and abs(a['b_mm'] - b['b_mm'] * ratio) < 2e-3, (a, b)
        # the display magnification is re-chosen per level (props.scale): compare reach per unit magnification
        got = (a['reach'] / a['scale']) / (b['reach'] / b['scale'])
        assert abs(got - ratio) < 1e-3 * ratio + 2e-3 / max(b['a_mm'], 1e-9), (a['reach'], a['scale'], b['reach'], b['scale'])
    first = after['features'][0] if after['features'] else None
    return {'n': len(after['features']), 'ratio_expected': ratio,
            'first': first and {'name': first['name'], 'a95_mm': before['features'][0]['a_mm'], 'a99_mm': first['a_mm'],
                                'scale95': before['features'][0]['scale'], 'scale99': first['scale'],
                                'reach_per_scale_ratio': (first['reach'] / first['scale'])
                                / (before['features'][0]['reach'] / before['features'][0]['scale'])}}


def check_project_crs(page, base):
    """Project CRS selector: catalog search, custom TM define (ellipsoid magnification), describe; does not write the live project."""
    cat = page.evaluate('async (u) => (await fetch(u)).json()', base + '/api/crs/catalog?q=4547')
    assert cat['crs'][0]['id'] == 'EPSG:4547' and '112.5' in cat['crs'][0]['area_of_use']
    defined = page.evaluate("""async (u) => (await fetch(u, {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({ellipsoid:'CGCS2000', cm:113.5, h0:80, lat0:30.5, name:'某市独立', lat:30.5, lon:113.5})})).json()""",
        base + '/api/crs/define')
    assert defined['crs'].startswith('TM:ell=CGCS2000') and defined['info']['h0'] == 80
    assert abs(defined['forward']['E'] - 500000) < 1e-4 and defined['info']['a_prime'] > 6378137
    rec = page.evaluate('async (u) => (await fetch(u)).json()', base + '/api/crs/describe?crs=' + defined['crs'])
    assert rec['name'] == '某市独立' and rec['cm'] == 113.5
    page.evaluate('document.getElementById("project-crs-block").open = true')
    page.fill('#crs-search', '4547')
    page.wait_for_function('window.ctrlnetCrs && window.ctrlnetCrs.lastSearch && window.ctrlnetCrs.lastSearch.some(r => r.id === "EPSG:4547")', timeout=15000)
    text = page.inner_text('#crs-results')
    assert 'EPSG:4547' in text and 'CGCS2000' in text
    return {'catalog': cat['crs'][0]['id'], 'defined': defined['crs'], 'a_prime': defined['info']['a_prime']}


def check_china_crs(page, base):
    """China CRS table via the live server (fetched from the page, same origin): forward / inverse of 8 CRS x 3 points
    == PROJ 9.8.1 (tests/data/china_crs_proj_reference.json), and EPSG's 'no public parameters' answers."""
    ref = json.loads((ROOT / 'tests' / 'data' / 'china_crs_proj_reference.json').read_text(encoding='utf-8'))
    pick = [c for c in ref['crs'] if c['code'] in (4490, 4513, 4548, 2370, 2384, 21413, 2401, 21453)] or ref['crs'][:8]
    worst = 0.0
    for c in pick:
        for pt in c['points']:
            r = page.evaluate('async (u) => (await fetch(u)).json()', f"{base}/api/crs/china/{c['code']}?lat={pt['lat']}&lon={pt['lon']}&east={pt['E']}&north={pt['N']}")
            worst = max(worst, abs(r['forward']['E'] - pt['E']), abs(r['forward']['N'] - pt['N']),
                        abs(r['inverse']['lat'] - pt['lat_back']) * 111320.0, abs(r['inverse']['lon'] - pt['lon_back']) * 111320.0 * math.cos(math.radians(pt['lat_back'])))
    assert worst < 1e-6, worst
    st = page.evaluate('async (u) => (await fetch(u)).json()', base + '/api/crs/transformation?source=xian1980&target=cgcs2000')
    assert st['status'] == 'none' and st['operations'] == [] and 'ctrlnet helmert estimate' in st['advice'], st
    st2 = page.evaluate('async (u) => (await fetch(u)).json()', base + '/api/crs/transformation?source=beijing1954&target=wgs84')
    assert st2['status'] == 'regional' and len(st2['operations']) == 6, st2
    lst = page.evaluate('async (u) => (await fetch(u)).json()', base + '/api/crs/china?datum=cgcs2000&width=3')
    assert len(lst['crs']) == 42
    return {'crs_checked': len(pick), 'points': 3 * len(pick), 'worst_vs_proj_m': worst}


def check_hybrid_leveling_datum(page, base):
    """Combined-adjustment levelling datums share the stand-alone options and error rules.

    The hybrid synthetic project has a fixed_3d / fixed_h height, so a free / quasi datum is rejected
    (422, same wording as the stand-alone engine). The default auto path stays a fixed-height datum.
    """
    assert page.locator('#measured-leveling-datum').count() == 1
    ok = page.request.get(base + '/api/adjust/measured?scenario=base&model=hybrid&zeta=plane')
    assert ok.ok, ok.status
    body = ok.json()
    assert body.get('leveling_datum') == 'fixed' and body.get('datum') == 'fixed', body.get('leveling_datum')
    for spec in ('free', 'quasi:A'):
        bad = page.request.get(base + f'/api/adjust/measured?scenario=base&model=hybrid&zeta=plane&leveling_datum={spec}')
        assert bad.status == 422, (spec, bad.status)
        assert '固定' in bad.text(), bad.text()[:300]
    return {'default': body['leveling_datum'], 'free_rejected': True}


def check_robust(page, base, kind):
    """Robust estimation (IGG-III / Huber) from the panel: the detail block lists parameters, one row per iteration
    (weight factors of the down-weighted / rejected observations), the final weights and the comparison with Baarda;
    custom k0 / k1 / c reach the server; 'none' hides the block again. Hybrid: IGG-III rejects exactly L34."""
    def run(method, k0='', k1='', c=''):
        page.select_option('#measured-robust', method)
        page.fill('#measured-robust-k0', k0)
        page.fill('#measured-robust-k1', k1)
        page.fill('#measured-robust-c', c)
        page.evaluate('window.ctrlnetMeasured = null')
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden', timeout=120000)
        return page.evaluate('window.ctrlnetMeasured')

    def blocks(data):
        top = data.get('robust') and ('planar' in (data.get('network_types') or ['planar']) or not data.get('components'))
        found = [(data.get('network_type'), data['robust'])] if top else []
        found += [(c['network_type'], c['robust']) for c in data.get('components') or [] if c.get('robust')]
        return found

    rec = {}
    assert page.locator('#measured-robust-engine').count() == 1
    data = run('igg3')
    found = blocks(data)
    assert found, 'no robust block in the result'
    # product default for the planar block is the shared IRLS engine
    planar_blocks = [b for t, b in found if (t or 'planar') == 'planar' or t in (None, 'planar')]
    if kind == 'mixed' or planar_blocks:
        assert all(b.get('engine') == 'irls' for b in (planar_blocks or [found[0][1]]))
    assert not page.evaluate('document.querySelector("#measured-robust-detail").hidden')
    assert page.locator('#measured-robust-detail details.measured-robust-block').count() == len(found)
    first = page.locator('#measured-robust-detail details.measured-robust-block').first
    text = first.inner_text()
    assert 'IGG-III（k0 1.50，k1 3.00）' in text and 'Baarda' in text, text[:300]
    n_rows = first.locator('table.robust-iterations tbody tr').count()
    assert n_rows == found[0][1]['n_iterations'], (n_rows, found[0][1]['n_iterations'])
    rec['igg3'] = {t: {'rejected': b['rejected'], 'downweighted': b['downweighted'], 'iterations': b['n_iterations'],
                       'converged': b['converged'], 'fallback': b.get('fallback')} for t, b in found}
    if kind == 'hybrid':
        b = data['robust']
        assert b['rejected'] == ['L34'] and b['comparison']['agree'] and b['converged'], b['rejected']
        assert 'L34' in text and '一致' in text and b['iterations'][-1]['factors']['L34'] == 0.0
        assert page.locator('#measured-robust-detail table.robust-weights tbody tr').count() >= 1
        assert '稳健 igg3' in page.inner_text('#measured-summary')
        page.locator('#measured-robust-detail').screenshot(path=str(out / 'hybrid-robust-detail.png'))
    if kind == 'leveling':  # +40 mm on AB: the loop is too small to separate AB / DA -> Huber fallback is flagged
        lb = data['components'][0]['robust'] if data.get('components') else data['robust']
        assert lb['rejected'] == ['AB'] or lb.get('fallback') == 'huber', lb
    custom = run('igg3', k0='2', k1='4.5')
    assert [(b['k0'], b['k1']) for _, b in blocks(custom)] == [(2.0, 4.5)] * len(blocks(custom))
    assert 'IGG-III（k0 2.00，k1 4.50）' in page.inner_text('#measured-robust-detail')
    hub = run('huber', c='1')
    assert all(b['c'] == 1.0 and b['method'] == 'huber' for _, b in blocks(hub))
    assert 'Huber（c 1.000）' in page.inner_text('#measured-robust-detail')
    rec['huber'] = {t: {'rejected': b['rejected'], 'downweighted': b['downweighted']} for t, b in blocks(hub)}
    bad = page.request.get(base + '/api/adjust/measured?scenario=base&robust=igg3&robust_k0=4&robust_k1=3')
    assert bad.status == 422, bad.status
    if kind == 'mixed':
        page.select_option('#measured-robust-engine', 'legacy')
        old_eng = run('igg3')
        pb = [b for t, b in blocks(old_eng) if (t or 'planar') == 'planar']
        assert pb and all(b.get('engine') == 'legacy' for b in pb), pb
        page.select_option('#measured-robust-engine', '')
    run('none')
    assert page.evaluate('document.querySelector("#measured-robust-detail").hidden')
    return rec


def check_vce(page, base):
    """Variance component estimation (hybrid model): the panel's method / reference group / minimum redundancy reach the
    server, the detail block lists one row per group and per iteration, the summary row and the report links carry the
    option, the downloaded Markdown report has the section, and the separate model refuses it (HTTP 422)."""
    def run(method, ref='', minred=''):
        page.select_option('#measured-vce', method)
        page.select_option('#measured-vce-reference', ref)
        page.fill('#measured-vce-minred', minred)
        page.evaluate('window.ctrlnetMeasured = null')
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden', timeout=120000)
        return page.evaluate('window.ctrlnetMeasured')

    rec = {}
    page.select_option('#measured-robust', 'none')
    data = run('helmert')
    v = data['vce']
    assert v['method'] == 'helmert' and v['converged'] and [g['group'] for g in v['groups']] == ['distance', 'angle', 'leveling', 'gnss3d']
    assert data['snooping']['removed'] == ['L34']
    assert not page.evaluate('document.querySelector("#measured-vce-detail").hidden')
    assert page.locator('#measured-vce-detail table.vce-groups tbody tr').count() == 4
    assert page.locator('#measured-vce-detail table.vce-history tbody tr').count() == v['iterations']
    vtext = page.inner_text('#measured-vce-detail')
    assert 'Helmert 严密公式' in vtext and '多余度过小，未估计' in vtext and '顺序：' in vtext, vtext[:400]
    assert '方差分量 Helmert' in page.inner_text('#measured-summary')
    page.locator('#measured-vce-detail').screenshot(path=str(out / 'hybrid-vce-detail.png'))
    rec['helmert'] = {g['group']: [round(g['factor'], 4), g['status'], round(g['redundancy'], 2)] for g in v['groups']}
    rec['iterations'] = v['iterations']
    ref = run('forstner', ref='gnss3d', minred='1')
    g = {x['group']: x for x in ref['vce']['groups']}
    assert ref['vce']['method'] == 'forstner' and ref['vce']['reference'] == 'gnss3d'
    assert g['gnss3d']['factor'] == 1.0 and g['gnss3d']['status'] == 'reference' and g['angle']['status'] == 'estimated'
    assert g['distance']['status'] == 'low_redundancy' and g['distance']['factor'] == 1.0  # drifts to r < 1: back to 1
    assert ref['vce']['min_redundancy'] == 1.0
    rec['forstner_reference'] = {k: [round(x['factor'], 4), x['status']] for k, x in g.items()}
    links = page.evaluate('[...document.querySelectorAll("a")].map(a => a.getAttribute("href") || "").filter(h => h.includes("/api/report"))')
    assert links and all('vce=forstner' in h and 'vce_reference=gnss3d' in h and 'vce_min_redundancy=1' in h for h in links), links
    md = page.request.get(base + '/api/report?scenario=base&format=md&measured_model=hybrid&measured_zeta=plane&vce=helmert')
    assert md.status == 200 and '方差分量估计（Helmert 严密公式）' in md.text(), md.status
    plain = page.request.get(base + '/api/report?scenario=base&format=md&measured_model=hybrid&measured_zeta=plane')
    assert plain.status == 200 and '方差分量估计' not in plain.text()
    bad = page.request.get(base + '/api/adjust/measured?scenario=base&model=separate&vce=helmert')
    assert bad.status == 422 and '联合平差' in bad.text(), bad.status
    bad = page.request.get(base + '/api/report?scenario=base&format=md&measured_model=separate&vce=helmert')
    assert bad.status == 400, bad.status
    run('none')
    assert page.evaluate('document.querySelector("#measured-vce-detail").hidden') and 'vce' not in page.evaluate('window.ctrlnetMeasured')
    return rec


def check_closures(page, base, kind):
    """Pre-adjustment closure panel: browser result == /api/closures JSON, one table row per loop / route /
    repeat, '超限' cells == n_failed, book misclosures (Ghilani 12.1: −12 / −6 / +10 mm, +40 mm in the loops
    through AB in the levelling project with the imported AB blunder; 17.8: 6 loops,
    1 route A→B, 2 repeated baselines), hybrid: failing levelling loops all contain the blundered L34."""
    page.evaluate('document.getElementById("closure-check").open = true')
    hint = page.inner_text('#closure-session-hint')
    assert 'session' in hint and '没有 session' in hint
    assert page.locator('#closure-gnss-grade').count() == 1
    page.select_option('#closure-grade', '3')
    page.fill('#closure-gnss-a', '5')
    page.fill('#closure-gnss-b', '1')
    page.evaluate('window.ctrlnetClosures = null')
    page.click('#closure-run')
    page.wait_for_function('window.ctrlnetClosures !== null', timeout=60000)
    data = page.evaluate('window.ctrlnetClosures')
    assert 'error' not in data, data
    api = page.request.get(base + '/api/closures?scenario=base&grade=3&gnss_a=5&gnss_b=1')
    assert api.ok and api.json() == data
    nets = {n['network']: n for n in data['networks']}
    expect = {'gnss': ['gnss3d'], 'leveling': ['leveling'], 'mixed': ['leveling'], 'hybrid': ['leveling', 'gnss3d']}[kind]
    assert [n['network'] for n in data['networks']] == expect, list(nets)
    tables = page.evaluate("""() => [...document.querySelectorAll('#closure-result table')].map(t => ({
        network: t.dataset.network, rows: t.querySelectorAll('tbody tr').length,
        fails: [...t.querySelectorAll('tbody td.fail')].length}))""")
    for t, n in zip(tables, data['networks']):
        assert t['network'] == n['network'] and t['rows'] == len(n['loops']) + len(n['repeats']), (t, n['network'])
        assert t['fails'] == n['n_failed'], (t, n['n_failed'])
    rec = {k: {f: n[f] for f in ('n_loops', 'n_routes', 'n_repeats', 'n_checked', 'n_failed', 'n_unchecked')}
           for k, n in nets.items()}
    if kind in ('leveling', 'mixed'):
        lev = nets['leveling']
        # leveling project carries the imported +40 mm AB blunder: book −12 / −6 → +28 / +34 in the loops through AB
        ab = 'Q' if kind == 'mixed' else 'A'
        want = [-12, -6, 10] if kind == 'mixed' else [10, 28, 34]
        assert sorted(round(lp['w_mm']) for lp in lev['loops']) == want and lev['n_unchecked'] == 3, lev['loops']
        if kind == 'leveling':
            assert all((round(lp['w_mm']) in (28, 34)) == ('AB' in [i.lstrip('−') for i in lp['observations']])
                       for lp in lev['loops']), lev['loops']
        assert all(lp['route'].startswith(ab + ' → ') for lp in lev['loops'])
        rec['leveling']['w_mm'] = [round(lp['w_mm'], 3) for lp in lev['loops']]
    if kind == 'gnss':
        g = nets['gnss3d']
        assert (g['n_loops'], g['n_routes'], g['n_repeats']) == (6, 1, 2), rec
        # no session column in this project → the fallback is stated, no synchronous loop is invented
        assert g['n_sync_loops'] == 0 and '没有 session' in g['sessions']['note'], g['sessions']
        assert '没有 session' in page.inner_text('#closure-status')
        assert '网形：独立边' in page.inner_text('#closure-status')
        assert g.get('layout') and g['layout']['n_independent'] == g['layout']['n_baselines']
        assert g['layout']['n_necessary'] == g['layout']['n_points'] - 1
        assert '布网：独立基线' in page.inner_text('#closure-status')
        api_l = page.request.get(base + '/api/closures?scenario=base&grade=3&gnss_a=5&gnss_b=1&min_indep_per_point=3')
        assert api_l.ok and api_l.json()['networks'][0]['layout']['min_indep_per_point'] == 3
        page.select_option('#closure-gnss-grade', 'E')  # Table 3 cap 10; existing loops stay within it
        page.evaluate('window.ctrlnetClosures = null')
        page.click('#closure-run')
        page.wait_for_function('window.ctrlnetClosures !== null', timeout=60000)
        gE = page.evaluate('window.ctrlnetClosures')['networks'][0]
        assert gE['table3']['n_max'] == 10 and gE['n_failed'] == g['n_failed']
        assert all(lp.get('n_ok') is not False for lp in gE['loops'])
        page.select_option('#closure-gnss-grade', '')
        page.select_option('#closure-gnss-rule', 'gb50026')  # asynchronous limit 2√n σ instead of 3√n σ
        page.evaluate('window.ctrlnetClosures = null')
        page.click('#closure-run')
        page.wait_for_function('window.ctrlnetClosures !== null', timeout=60000)
        g50 = page.evaluate('window.ctrlnetClosures')['networks'][0]
        assert g50['async_rule'] == 'gb50026' and all(
            abs(a['limit_component_mm'] * 2 - b['limit_component_mm'] * 3) < 1e-9
            for a, b in zip(g['loops'], g50['loops'])), g50['rule']
        rec['gnss3d']['gb50026_first_loop_limit_mm'] = round(g50['loops'][0]['limit_component_mm'], 3)
        page.select_option('#closure-gnss-rule', 'gb18314')
        route = next(lp for lp in g['loops'] if lp['kind'] == 'route')
        assert route['known'] == ['A', 'B'], route
        rec['gnss3d'].update(sigma_mm=g['sigma_mm'], max_ws_mm=max(lp['ws_mm'] for lp in g['loops']),
                             worst_ratio=max(lp['ratio'] for lp in g['loops']))
    if kind == 'hybrid':
        lev = nets['leveling']
        assert (lev['n_loops'], lev['n_routes']) == (2, 1) and lev['n_unchecked'] == 0, rec
        failed = [lp for lp in lev['loops'] if lp['ok'] is False]
        assert all('L34' in [i.lstrip('−') for i in lp['observations']] for lp in failed), failed
        ok_l34 = [lp for lp in lev['loops'] if 'L34' not in [i.lstrip('−') for i in lp['observations']]]
        assert all(lp['ok'] for lp in ok_l34), ok_l34
        rec['leveling']['loops'] = [{'route': lp['route'], 'w_mm': round(lp['w_mm'], 2), 'limit_mm': round(lp['limit_mm'], 2),
                                     'ok': lp['ok']} for lp in lev['loops']]
        page.select_option('#closure-grade', '2')  # 二等 4√L: the +30 mm L34 blunder must show up
        page.evaluate('window.ctrlnetClosures = null')
        page.click('#closure-run')
        page.wait_for_function('window.ctrlnetClosures !== null', timeout=60000)
        lev2 = page.evaluate('window.ctrlnetClosures')['networks'][0]
        f2 = [lp for lp in lev2['loops'] if lp['ok'] is False]
        assert f2 and all('L34' in [i.lstrip('−') for i in lp['observations']] for lp in f2), lev2['loops']
        assert all(lp['ok'] for lp in lev2['loops'] if 'L34' not in [i.lstrip('−') for i in lp['observations']])
        assert page.locator('#closure-result td.fail').count() == lev2['n_failed'] + page.evaluate(
            'window.ctrlnetClosures.networks[1].n_failed')
        page.select_option('#closure-grade', '3')
        page.select_option('#closure-terrain', 'mountain')  # 山区 ±15√L on loops: the 12√L limits grow by 15/12
        page.evaluate('window.ctrlnetClosures = null')
        page.click('#closure-run')
        page.wait_for_function('window.ctrlnetClosures !== null', timeout=60000)
        lev_m = page.evaluate('window.ctrlnetClosures')['networks'][0]
        for a, b in zip(lev['loops'], lev_m['loops']):
            if a['kind'] == 'loop':
                assert abs(b['limit_mm'] - a['limit_mm'] * 15 / 12) < 1e-9 and a['w_mm'] == b['w_mm'], (a, b)
        assert page.get_attribute('#report-pdf', 'href').count('terrain=mountain') == 1
        api_m = page.request.get(base + '/api/closures?scenario=base&grade=3&terrain=mountain&gnss_a=5&gnss_b=1')
        assert api_m.ok and api_m.json() == page.evaluate('window.ctrlnetClosures')
        rec['leveling']['mountain'] = [{'route': lp['route'], 'limit_mm': round(lp['limit_mm'], 2)} for lp in lev_m['loops']]
        page.select_option('#closure-terrain', 'plain')
        page.select_option('#closure-grade', '2')
        rec['leveling']['grade2'] = [{'route': lp['route'], 'w_mm': round(lp['w_mm'], 2), 'limit_mm': round(lp['limit_mm'], 2),
                                      'ok': lp['ok']} for lp in lev2['loops']]
    status = page.inner_text('#closure-status')
    assert ('超限' in status) == (page.evaluate('window.ctrlnetClosures.n_failed') > 0), status
    md = page.request.get(base + page.get_attribute('#closure-md', 'href'))
    assert md.ok and '闭合差检核（平差前）' in md.text(), md.status
    page.locator('#closure-check').screenshot(path=str(out / f'{kind}-closures.png'))
    page.evaluate('document.getElementById("closure-check").open = false')
    return rec


def check_plan(page, base):
    """Observation plan / polar stakeout panel on the reduction project (EPSG:4547, H + ζ): stakeout K1 → K2
    (both at their true grid position) must give back the raw slope distance and zenith of the ECEF forward
    model in reduction_raw_obs.csv; the plan mode lists the 4 occupied stations / 11 targets; CSV download."""
    import csv as _csv
    raw = {r['id']: r for r in _csv.DictReader(open(out / 'reduction_raw_obs.csv', encoding='utf-8'))}
    page.locator('#plan-panel summary').click()
    page.wait_for_function('document.querySelectorAll("#plan-station option").length > 1')
    page.select_option('#plan-station', 'K1')
    page.select_option('#plan-backsight', 'K2')
    page.fill('#plan-hi', '1.52')
    page.fill('#plan-ht', '1.75')
    page.evaluate('window.ctrlnetPlan = null')
    page.click('#plan-run')
    page.wait_for_function('window.ctrlnetPlan !== null', timeout=60000)
    sk = page.evaluate('window.ctrlnetPlan')
    assert 'error' not in sk and sk['mode'] == 'stakeout' and sk['surface'] == 'ellipsoid', sk.get('error')
    rows = sk['stations'][0]['rows']
    assert [r['target'] for r in rows] == ['K2', 'K3', 'K4'] and rows[0]['angle_dms'] == '0°00′00.0″', rows
    r12 = raw['K1-K2-d']
    ds_mm = (rows[0]['slope_m'] - float(r12['value'])) * 1000
    dz_s = (rows[0]['zenith_deg'] - float(r12['zenith'])) * 3600
    # pts.csv stores E/N to 0.1 mm (4 decimals): the slope distance can differ by up to √2·0.05 mm
    assert abs(ds_mm) < 0.1 and abs(dz_s) < 0.005, (ds_mm, dz_s)
    cells = page.eval_on_selector_all('#plan-result tbody tr', 'els => els.map(e => [...e.children].map(c => c.textContent))')
    assert len(cells) == 3 and cells[0][0] == 'K2（后视）' and cells[0][1] == '0°00′00.0″', cells
    assert cells[0][4].replace(',', '') == f"{rows[0]['slope_m']:.4f}", cells[0]  # fmt() groups thousands
    page.locator('#plan-panel').screenshot(path=str(out / 'plan-stakeout.png'))
    page.select_option('#plan-station', '')
    page.evaluate('window.ctrlnetPlan = null')
    page.click('#plan-run')
    page.wait_for_function('window.ctrlnetPlan !== null', timeout=60000)
    pl = page.evaluate('window.ctrlnetPlan')
    assert pl['mode'] == 'plan' and pl['n_stations'] == 4 and pl['n_rows'] == 11, (pl.get('n_stations'), pl.get('n_rows'))
    assert page.locator('#plan-result table').count() == 4
    csv_text = page.request.get(base + page.get_attribute('#plan-csv', 'href')).text().lstrip('\ufeff')
    assert len([ln for ln in csv_text.splitlines() if ln]) == 12 and csv_text.startswith('station,backsight,target')
    md = page.request.get(base + page.get_attribute('#plan-md', 'href'))
    assert md.ok and md.text().count('## 测站 ') == 4
    page.locator('#plan-panel').screenshot(path=str(out / 'plan-observation.png'))
    page.locator('#plan-panel summary').click()
    return {'stakeout_K1_K2': {'slope_m': rows[0]['slope_m'], 'raw_slope_m': float(r12['value']), 'd_slope_mm': ds_mm,
                               'zenith_dms': rows[0]['zenith_dms'], 'd_zenith_arcsec': dz_s,
                               'horizontal_m': rows[0]['horizontal_m'], 'grid_m': rows[0]['grid_m'],
                               'line_scale': rows[0]['line_scale']},
            'plan': {'n_stations': pl['n_stations'], 'n_rows': pl['n_rows'],
                     'backsights': {s['station']: s['backsight'] for s in pl['stations']}}}


def check_confidence(page, kind):
    """User-selected ellipse confidence (99 %): measured factors √(2F(0.01; 2, dof)) (χ² without redundancy),
    √F(0.01; 1, dof) / √(3F(0.01; 3, dof)) for GNSS / hybrid, rescaled semi-axes, drawn size, labels, export header,
    report link; a-priori factor √χ²(0.01; 2) = 3.0349 via the design button; then back to 95 %."""
    from math import sqrt
    from scipy.stats import chi2, f
    before = _dashboard_overlay(page)
    _pick_conf(page, '99')
    dash = check_dashboard_level(page, before)
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    data = page.evaluate('window.ctrlnetMeasured')
    sets = _ell_sets(data)
    assert sets, data.keys()
    rec = {'measured': []}
    for e in sets:
        dof, post = e['dof'], e['posterior']
        want = sqrt(2 * f.isf(0.01, 2, dof)) if post and dof >= 1 else sqrt(chi2.isf(0.01, 2))
        assert e['confidence'] == 0.99 and abs(e['factor'] - want) < 1e-9, (e['factor'], want, dof)
        if 'factor_3d' in e:
            w1 = sqrt(f.isf(0.01, 1, dof)) if post and dof >= 1 else sqrt(chi2.isf(0.01, 1))
            w3 = sqrt(3 * f.isf(0.01, 3, dof)) if post and dof >= 1 else sqrt(chi2.isf(0.01, 3))
            assert abs(e['factor_1d'] - w1) < 1e-9 and abs(e['factor_3d'] - w3) < 1e-9, e
        for r in e['points'] + e['relative']:
            assert abs(r['a_conf_mm'] - r['a_mm'] * e['factor']) < 1e-9 * max(1.0, r['a_conf_mm'])
        rec['measured'].append({'dof': dof, 'posterior': post, 'factor': e['factor'], 'method': e['method']})
    info = page.evaluate('window.ctrlnetEllipses')
    assert info['confidence'] == 0.99 and page.inner_text('#mell-level-conf') == '99%', info
    first = sets[0]['points'][0]
    far = page.evaluate("""(name) => { const pt = window.ctrlnetPointLatLngs()[name]; let far = 0, tip = '';
        window.ctrlnetEllipseLayer.eachLayer(l => { const t = l.getTooltip().getContent(); if (!t.startsWith(name + ' ·')) return;
          tip = t; l.getLatLngs()[0].forEach(c => { far = Math.max(far, Math.hypot(c.lat - pt.lat, c.lng - pt.lng)); }); });
        return [far, tip]; }""", first['name'])
    assert abs(far[0] - first['a_conf_mm'] / 1000 * info['scale']) < 1e-6 * max(1.0, far[0]) and '99% 椭圆' in far[1], far
    href = page.get_attribute('#measured-ellipse-csv', 'href')
    assert 'confidence=99' in href, href
    csv = page.request.get('/'.join(page.url.split('/')[:3]) + href)
    assert csv.ok and csv.text().split('\n')[0].split(',')[8] == 'a99_mm', csv.text()[:120]
    assert 'confidence=99' in page.get_attribute('#report-html', 'href')
    rec.update(first={'name': first['name'], 'a_mm': first['a_mm'], 'a99_mm': first['a_conf_mm'], 'drawn_m': far[0]},
               scale=info['scale'])
    page.locator('#map').screenshot(path=str(out / f'{kind}-ellipses-99-map.png'))
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#design-ellipse-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    dsets = _ell_sets(page.evaluate('window.ctrlnetMeasured'))
    assert dsets and all(abs(e['factor'] - sqrt(chi2.isf(0.01, 2))) < 1e-12 and e['confidence'] == 0.99 for e in dsets)
    assert '最大 99% 长半轴' in page.inner_text('#measured-summary')
    rec['design_factor'] = dsets[0]['factor']
    rec['dashboard'] = dash
    _pick_conf(page, '95')
    back = _dashboard_overlay(page)
    assert back['level'] == 0.95 and all(abs(f['a_mm'] - g['a_mm']) < 1e-9 for f, g in zip(back['features'], before['features'])), back
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    assert all(e['confidence'] == 0.95 for e in _ell_sets(page.evaluate('window.ctrlnetMeasured')))
    assert page.inner_text('#mell-level-conf') == '95%' and 'confidence=' not in page.get_attribute('#report-html', 'href')
    return rec


def check_design_ellipses(page, kind):
    """A-priori (design) ellipses via the panel button: σ0 = 1, χ² factor 2.4477 (95 %), drawn at true size × scale,
    design export links, a-priori tolerance check (fail at half the largest relative a95, pass at 20 mm + 50 ppm);
    then the measured view is restored."""
    rec, sets = {}, []
    for spec, expect_fail in ((None, None), ('tight', True), ('20mm+50ppm', False)):
        if spec == 'tight':
            spec = f"{0.5 * max(r['a_conf_mm'] for e in sets for r in e['relative']):.4f}mm+0ppm"
        page.fill('#measured-tolerance', spec or '')
        page.evaluate('window.ctrlnetMeasured = null')
        page.click('#design-ellipse-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        data = page.evaluate('window.ctrlnetMeasured')
        assert data['mode'] == 'design', data.keys()
        if data.get('network_type') == 'hybrid':
            sets = [data['ellipses']]
        else:
            sets = ([data['ellipses']] if data.get('ellipses') else []) + [c['ellipses'] for c in data['components']]
        assert sets and all(abs(e['factor'] - 2.447746830680816) < 1e-9 and e['a_priori'] for e in sets), sets
        assert page.get_attribute('#measured-result', 'data-source') == 'design'
        assert page.locator('#measured-md').is_hidden() and page.locator('#measured-table-wrap').is_hidden()
        assert '/api/design/ellipses?' in page.get_attribute('#measured-ellipse-csv', 'href')
        info = page.evaluate('window.ctrlnetEllipses')
        n_pts, n_rel = sum(len(e['points']) for e in sets), sum(len(e['relative']) for e in sets)
        assert info['points'] == n_pts and info['relative'] == n_rel, (info, n_pts, n_rel)
        if spec is None:
            first = sets[0]['points'][0]
            far = page.evaluate("""(name) => { const pt = window.ctrlnetPointLatLngs()[name]; let far = 0;
                window.ctrlnetEllipseLayer.eachLayer(l => { if (!l.getTooltip().getContent().startsWith(name + ' · 先验')) return;
                  l.getLatLngs()[0].forEach(c => { far = Math.max(far, Math.hypot(c.lat - pt.lat, c.lng - pt.lng)); }); });
                return far; }""", first['name'])
            assert abs(far - first['a_conf_mm'] / 1000 * info['scale']) < 1e-6 * max(1.0, far), (far, first, info)
            assert page.locator('#measured-tolerance-result').is_hidden()
            csv = page.request.get('/'.join(page.url.split('/')[:3]) + page.get_attribute('#measured-ellipse-csv', 'href'))
            assert csv.ok and csv.text().startswith('type,name,from,to'), csv.status
            rec.update(points=n_pts, relative=n_rel, auto_scale=info['scale'], csv_rows=csv.text().count('\n') - 1,
                       first={'name': first['name'], 'a_mm': first['a_mm'], 'a95_mm': first['a_conf_mm'], 'drawn_m': far},
                       text=page.inner_text('#measured-summary').split('\n')[:4])
            page.evaluate('window.ctrlnetFitEllipses()'); page.wait_for_timeout(400)
            page.locator('#map').screenshot(path=str(out / f'{kind}-design-ellipses-map.png'))
            page.locator('#measured-panel').screenshot(path=str(out / f'{kind}-design-ellipses-panel.png'))
        else:
            text = page.inner_text('#measured-tolerance-result')
            n_fail = page.locator('path.mell-fail').count()
            assert '先验 相对限差' in text and ('超限' in text) == expect_fail and (n_fail > 0) == expect_fail, (spec, text)
            rec[spec] = {'text': text.split('\n')[0], 'failed_drawn': n_fail}
            if expect_fail:
                page.locator('#measured-tolerance-result').screenshot(path=str(out / f'{kind}-design-tolerance-fail.png'))
    page.fill('#measured-tolerance', '')
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    assert page.get_attribute('#measured-result', 'data-source') == 'measured' and not page.locator('#measured-md').is_hidden()
    return rec


def check_ellipses(page, kind):
    """Measured error ellipses on the map: counts, true geometry × exaggeration, std/95 % toggle, manual scale,
    and the panel's relative tolerance (fail at half the largest relative a95, pass with 20 mm + 50 ppm)."""
    data = page.evaluate('window.ctrlnetMeasured')
    if data.get('network_type') == 'hybrid':
        sets = [data['ellipses']]
    else:
        sets = ([data['ellipses']] if 'planar' in (data.get('network_types') or ['planar']) and data.get('ellipses') else [])
        sets += [c['ellipses'] for c in data.get('components') or [] if c.get('ellipses')]
    n_pts, n_rel = sum(len(e['points']) for e in sets), sum(len(e['relative']) for e in sets)
    assert n_pts > 0 and not page.locator('#measured-ellipse-ctl').is_hidden()
    info = page.evaluate('window.ctrlnetEllipses')
    assert info['points'] == n_pts and info['relative'] == n_rel and info['level'] == 'conf', (info, n_pts, n_rel)
    assert page.locator('path.mell-point').count() == n_pts and page.locator('path.mell-rel').count() == n_rel
    first = sets[0]['points'][0]
    geom = """([name, std]) => { const L0 = window.ctrlnetEllipseLayer; const pt = window.ctrlnetPointLatLngs()[name];
        let far = 0; L0.eachLayer(l => { const ll = l.getLatLngs()[0]; const tt = l.getTooltip().getContent();
          if (!tt.startsWith(name + ' ·')) return;
          ll.forEach(c => { far = Math.max(far, Math.hypot(c.lat - pt.lat, c.lng - pt.lng)); }); });
        return far; }"""
    scale = info['scale']
    far95 = page.evaluate(geom, [first['name'], False])
    assert abs(far95 - first['a_conf_mm'] / 1000 * scale) < 1e-6 * max(1.0, far95), (far95, first, scale)
    page.select_option('#mell-level', 'standard')
    far1 = page.evaluate(geom, [first['name'], True])
    assert abs(far1 - first['a_mm'] / 1000 * scale) < 1e-6 * max(1.0, far1), (far1, first)
    page.select_option('#mell-scale', '10')
    assert page.evaluate('window.ctrlnetEllipses.scale') == 10 and '放大 10×' in page.inner_text('#mell-note')
    page.uncheck('#mell-rel')
    assert page.locator('path.mell-rel').count() == 0
    page.check('#mell-rel'); page.select_option('#mell-scale', 'auto'); page.select_option('#mell-level', 'conf')
    page.evaluate('window.ctrlnetFitEllipses()'); page.wait_for_timeout(400)
    page.locator('#map').screenshot(path=str(out / f'{kind}-ellipses-map.png'))
    rec = {'points': n_pts, 'relative': n_rel, 'auto_scale': scale,
           'first': {'name': first['name'], 'a95_mm': first['a_conf_mm'], 'drawn_m': far95}}
    tight = 0.5 * max(r['a_conf_mm'] for e in sets for r in e['relative'])  # half the largest relative a95: must fail
    for spec, expect_fail in ((f'{tight:.4f}mm+0ppm', True), ('20mm+50ppm', False)):
        page.fill('#measured-tolerance', spec)
        page.evaluate('window.ctrlnetMeasured = null')
        page.click('#measured-run')
        page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
        box = page.locator('#measured-tolerance-result')
        assert not box.is_hidden()
        text = box.inner_text()
        n_fail = page.locator('path.mell-fail').count()
        assert ('超限' in text) == expect_fail and (n_fail > 0) == expect_fail, (spec, text, n_fail)
        assert (page.locator('#measured-tolerance-result .fail').count() > 0) == expect_fail
        rec[spec] = {'text': text.split('\n')[0], 'failed_drawn': n_fail}
        if expect_fail:
            page.locator('#measured-tolerance-result').screenshot(path=str(out / f'{kind}-tolerance-fail.png'))
            page.evaluate('window.ctrlnetFitEllipses()'); page.wait_for_timeout(400)
            page.locator('#map').screenshot(path=str(out / f'{kind}-tolerance-fail-map.png'))
    assert 'tolerance=20mm%2B50ppm' in page.get_attribute('#measured-ellipse-csv', 'href')
    page.fill('#measured-tolerance', '')
    page.evaluate('window.ctrlnetMeasured = null')
    page.click('#measured-run')
    page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
    assert page.locator('#measured-tolerance-result').is_hidden()
    return rec


def run_reduction(browser, temp):
    from math import hypot
    from test_reduction import _network_files
    from ctrlnet.fieldio import create_project

    work = Path(temp) / 'reduction'
    work.mkdir()
    grid = _network_files(work)
    db = work / 'reduction.sqlite'
    # points only (zero observations): the dashboard must load and say why there is no precision yet;
    # the raw field values then arrive through the panel import
    create_project(db, (work / 'pts.csv').read_text(encoding='utf-8'), crs='EPSG:4547', name='归算演示')
    shutil.copy(work / 'obs.csv', out / 'reduction_raw_obs.csv')
    env = dict(os.environ, CTRLNET_DB=str(db), CTRLNET_THESIS_DB=str(work / 'eng.sqlite'),
               PYTHONPATH=str(ROOT / 'src') + os.pathsep + os.environ.get('PYTHONPATH', ''))
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--host', '127.0.0.1',
                               '--port', str(port), '--log-level', 'error'], env=env)
    try:
        _wait_server(base + '/api/health')
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        notice = page.inner_text('#analysis-notice')
        assert '方案还没有观测' in notice, notice
        n_points_empty = page.evaluate("document.querySelectorAll('#top-stats .stat b')[0].textContent")
        assert n_points_empty == '4', n_points_empty
        page.screenshot(path=str(out / 'zero-observations-dashboard.png'))
        page.locator('#scenario-meta').screenshot(path=str(out / 'zero-observations-notice.png'))
        assert page.request.get(base + '/api/report.md?scenario=base').status == 409
        page.locator('#measured-panel').scroll_into_view_if_needed()
        page.wait_for_function('window.ctrlnetImportBound')
        page.click('#measured-import summary')
        assert page.is_hidden('#measured-reduce-opts')
        page.check('#measured-reduce')
        assert page.is_visible('#measured-reduce-opts')
        page.fill('#measured-reduce-k', '0.13')
        page.set_input_files('#measured-file', str(out / 'reduction_raw_obs.csv'))
        page.click('#measured-import-run')
        page.wait_for_function('window.ctrlnetMeasuredImport')
        imp = page.evaluate('window.ctrlnetMeasuredImport')
        red = imp['reduction']
        assert red['crs'] == 'EPSG:4547' and red['counts']['distance'] == 11 and red['counts']['direction'] == 11, red
        assert imp['updated'] == 0 and imp['added'] == 22, imp
        status = page.inner_text('#measured-status')
        assert '归算至 EPSG:4547' in status and '线尺度比' in status, status
        page.locator('#measured-panel').screenshot(path=str(out / 'reduction-import-panel.png'))
        data = run_panel(page, base)  # reloads the dashboard: the notice is gone, precision is shown
        assert page.locator('#analysis-notice').count() == 0
        err = {p['name']: hypot(p['E'] - grid[p['name']][0], p['N'] - grid[p['name']][1]) * 1000 for p in data['points']}
        assert max(err.values()) < 1.0, err
        md = page.request.get(base + '/api/report.md?scenario=base')
        assert md.ok and '### 2.3 观测归算至投影面' in md.text() and '斜距+天顶距' in md.text()
        (out / 'reduction-report.md').write_text(md.text(), encoding='utf-8')
        page.locator('#measured-panel').screenshot(path=str(out / 'reduction-measured-panel.png'))
        ellipses_planar = check_ellipses(page, 'planar')
        ellipses_planar['design'] = check_design_ellipses(page, 'planar')
        ellipses_planar['confidence99'] = check_confidence(page, 'planar')
        plan = check_plan(page, base)
        helmert = run_helmert_panel(page)
        assert not errors, errors
        page.close()
        return {'plan': plan, 'import': {k: imp[k] for k in ('imported', 'updated', 'added', 'version')},
                'reduction': {k: red[k] for k in ('crs', 'counts', 'line_scale_min', 'line_scale_max',
                                                  'max_distance_change_mm', 'max_angular_correction_arcsec')},
                'zero_observation_notice': notice, 'status': status, 'dof': data['dof'], 'sigma0_hat': data['sigma0_hat'],
                'error_vs_true_grid_mm': err, 'page_errors': errors, 'helmert': helmert, 'ellipses': ellipses_planar}
    finally:
        server.terminate()
        server.wait(timeout=20)


def run_gridshift(browser, temp):
    """NTv2 grid shift in the panel: DHDN / 3-degree GK zone 3 project, BETA2007.gsb (AdV) uploaded, preview to
    ETRS89 / UTM 32N; the inverse without a target CRS must warn about the ellipsoid."""
    from math import cos, hypot, radians
    import numpy as np
    from ctrlnet.gridshift import read_grid
    from ctrlnet.helmert import geodetic_to_geocentric
    from ctrlnet.store import save_project
    from ctrlnet.tmcrs import tm_forward, tm_inverse, tm_params

    work = Path(temp) / 'gridshift'
    work.mkdir()
    tm = tm_params('EPSG:31467')
    pts, ecef = [], {}
    for name, lat, lon, H in (('A', 50.10, 8.60, 110.0), ('B', 50.16, 8.72, 150.0), ('C', 50.05, 8.80, 95.0)):
        e, n = tm_forward(lat, lon, tm)
        pts.append({'name': name, 'E': e, 'N': n, 'fixed': name == 'A', 'elevation_m': H, 'metadata': {'zeta_m': 47.5}})
        ecef[name] = geodetic_to_geocentric(lat, lon, H + 47.5, 'BESSEL')
    d = ecef['B'] - ecef['A']
    obs = [{'kind': 'gnss3d', 'id': 'AB', 'from': 'A', 'to': 'B', 'dX': d[0], 'dY': d[1], 'dZ': d[2],
            'cov': (np.eye(3) * 1e-6).tolist()},
           {'kind': 'distance', 'id': 'BC', 'from': 'B', 'to': 'C', 'value_m': 1000.0}]
    db = work / 'dhdn.sqlite'
    save_project(db, {'name': 'DHDN 格网转换', 'crs': 'EPSG:31467', 'points': pts, 'observations': obs})
    gsb = out / 'BETA2007.gsb'
    shutil.copy(ROOT / 'tests' / 'data' / 'gridshift' / 'BETA2007.gsb', gsb)
    env = dict(os.environ, CTRLNET_DB=str(db), CTRLNET_THESIS_DB=str(work / 'eng.sqlite'),
               PYTHONPATH=str(ROOT / 'src') + os.pathsep + os.environ.get('PYTHONPATH', ''))
    port = _free_port()
    base = f'http://127.0.0.1:{port}'
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--host', '127.0.0.1',
                               '--port', str(port), '--log-level', 'error'], env=env)
    try:
        _wait_server(base + '/api/health')
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.goto(base + '/', wait_until='networkidle')
        page.wait_for_function('window.ctrlnetReady')
        page.locator('#measured-panel').scroll_into_view_if_needed()
        page.locator('#gridshift-import summary').click()
        page.wait_for_function('window.ctrlnetGridshift !== undefined')
        assert page.inner_text('#gridshift-status') == '未导入水平格网'
        assert page.is_disabled('#gridshift-preview-run')
        page.evaluate('window.ctrlnetGridshift = undefined')
        page.set_input_files('#gridshift-file', str(gsb))
        page.click('#gridshift-import-run')
        page.wait_for_function('window.ctrlnetGridshift && (window.ctrlnetGridshift.grid || window.ctrlnetGridshift.error)')
        st = page.evaluate('window.ctrlnetGridshift')
        assert st.get('grid'), st
        status = page.inner_text('#gridshift-status')
        assert '工程点 3/3 在格网内' in status and 'DHDN90 3 点' in status and 'DHDN90 → ETRS89' in status, status
        page.fill('#gridshift-target-crs', 'EPSG:25832')
        page.evaluate('window.ctrlnetGridshiftPreview = null')
        page.click('#gridshift-preview-run')
        page.wait_for_function('window.ctrlnetGridshiftPreview')
        pv = page.evaluate('window.ctrlnetGridshiftPreview')
        assert not pv.get('error') and pv['warnings'] == [] and len(pv['rows']) == 3, pv
        rows = page.eval_on_selector_all('#gridshift-rows tr', 'els => els.map(e => [...e.children].map(c => c.textContent))')
        assert len(rows) == 3 and rows[0][1] == 'DHDN90', rows
        # same point through the library in-process (the library itself is checked against PROJ in pytest)
        gs = read_grid(gsb)
        lat, lon = tm_inverse(pts[0]['E'], pts[0]['N'], tm)
        la, lo = gs.apply(lat, lon)
        e_ref, n_ref = tm_forward(la, lo, tm_params('EPSG:25832'))
        r0 = next(r for r in pv['rows'] if r['name'] == 'A')
        assert abs(r0['E_new'] - e_ref) < 1e-6 and abs(r0['N_new'] - n_ref) < 1e-6
        # rough check of the ground shift with 1" of latitude ~ 30.9 m (the exact value uses the Bessel radii)
        dshift = hypot(r0['dlat_arcsec'] * 30.9, r0['dlon_arcsec'] * 30.9 * cos(radians(lat)))
        assert abs(r0['shift_m'] - dshift) < 0.01 * dshift and pv['max_horizontal_shift_m'] < 1000, (r0, dshift)
        assert rows[0][3] == f"{r0['shift_m']:.3f}", rows[0]
        pstatus = page.inner_text('#gridshift-status')
        assert pstatus.startswith('正算预览：3 点，EPSG:31467 → EPSG:25832，最大格网位移（地面）') and 'GNSS 基线 1 条' in pstatus, pstatus
        page.locator('#gridshift-import').screenshot(path=str(out / 'gridshift-panel.png'))
        # inverse without target CRS: the header says the 'to' side is GRS80, the project is Bessel -> warning
        page.check('#gridshift-inverse')
        page.fill('#gridshift-target-crs', '')
        page.evaluate('window.ctrlnetGridshiftPreview = null')
        page.click('#gridshift-preview-run')
        page.wait_for_function('window.ctrlnetGridshiftPreview')
        inv = page.evaluate('window.ctrlnetGridshiftPreview')
        assert inv['record']['direction'] == 'inverse' and any('格网文件头' in w for w in inv['warnings']), inv['warnings']
        page.locator('#gridshift-status').screenshot(path=str(out / 'gridshift-inverse-warning.png'))
        assert not errors, errors
        page.close()
        return {'status': status, 'preview_status': pstatus, 'preview_max_shift_m': pv['max_horizontal_shift_m'],
                'A': {'dlat_arcsec': r0['dlat_arcsec'], 'dlon_arcsec': r0['dlon_arcsec'], 'E_new': r0['E_new'],
                      'N_new': r0['N_new'], 'shift_m': r0['shift_m'], 'rough_shift_m': dshift},
                'gnss3d_baselines': pv['record']['gnss3d_baselines'], 'inverse_warnings': inv['warnings'],
                'page_errors': errors}
    finally:
        server.terminate()
        server.wait(timeout=20)


def run_helmert_panel(page):
    """Helmert block: seeded common points (CF parameters, 3 mm noise) -> estimate -> preview on the project."""
    import numpy as np
    from ctrlnet.helmert import Helmert, geodetic_to_geocentric

    rng = np.random.default_rng(42)
    true = Helmert(-12.5, 85.3, 40.2, 1.2, -0.8, 2.1, 3.4, convention='coordinate_frame')
    src = np.array([geodetic_to_geocentric(lat, lon, h, 'CGCS2000') for lat, lon, h in
                    ((23.0, 115.2, 50), (23.3, 115.6, 400), (22.9, 115.7, 120), (23.4, 115.1, 900), (23.15, 115.4, 300), (22.8, 115.3, 30))])
    dst = true.apply(src) + rng.normal(0, 0.003, src.shape)
    text = 'name,xs,ys,zs,xt,yt,zt\n' + ''.join(f'H{i + 1},{a[0]:.4f},{a[1]:.4f},{a[2]:.4f},{b[0]:.4f},{b[1]:.4f},{b[2]:.4f}\n'
                                                  for i, (a, b) in enumerate(zip(src, dst)))
    (out / 'helmert_common_points.csv').write_text(text, encoding='utf-8')
    page.wait_for_function('window.ctrlnetHelmertBound')
    page.click('#helmert-block summary')
    page.fill('#helmert-text', text)
    page.select_option('#helmert-convention', 'coordinate_frame')
    page.evaluate('window.ctrlnetHelmert = null')
    page.click('#helmert-run')
    page.wait_for_function('window.ctrlnetHelmert')
    est = page.evaluate('window.ctrlnetHelmert')
    p = est['parameters']
    assert p['method'] == 'Coordinate Frame (EPSG 1032)' and est['dof'] == 11, est['dof']
    z = [abs(p[k] - v) / est['sigma'][k] for k, v in zip(('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'ds'), true.values)]
    assert max(z) < 4 and 1.0 < est['sigma0_mm'] < 6.0, (z, est['sigma0_mm'])
    rows = page.eval_on_selector_all('#helmert-params tr', 'els => els.map(e => [...e.children].map(c => c.textContent))')
    assert len(rows) == 7 and rows[3][0] == 'rx (″)', rows
    assert page.get_attribute('#helmert-md', 'href').startswith('blob:')
    page.evaluate('window.ctrlnetHelmertPreview = null')
    page.click('#helmert-apply')
    page.wait_for_function('window.ctrlnetHelmertPreview')
    prev = page.evaluate('window.ctrlnetHelmertPreview')
    assert prev['dry_run'] and len(prev['rows']) == 4, prev
    assert page.eval_on_selector_all('#helmert-preview-rows tr', 'els => els.length') == 4
    status = page.inner_text('#helmert-status')
    assert '未写入工程' in status, status
    page.locator('#helmert-block').screenshot(path=str(out / 'helmert-panel.png'))
    # data snooping + symmetric adjustment: +80 mm on X of H3, σ_t 3 mm, σ_s 1 mm (Baarda w-test)
    lines = text.splitlines()
    cells = lines[3].split(',')
    cells[4] = f'{float(cells[4]) + 0.08:.4f}'
    lines[3] = ','.join(cells)
    blunder_text = '\n'.join(lines) + '\n'
    (out / 'helmert_common_points_blunder.csv').write_text(blunder_text, encoding='utf-8')
    page.fill('#helmert-text', blunder_text)
    page.check('#helmert-symmetric')
    page.check('#helmert-snoop')
    page.fill('#helmert-sigma-t', '3')
    page.fill('#helmert-sigma-s', '1')
    page.evaluate('window.ctrlnetHelmert = null')
    page.click('#helmert-run')
    page.wait_for_function('window.ctrlnetHelmert')
    snoop = page.evaluate('window.ctrlnetHelmert')
    assert snoop['symmetric'] and snoop['test'] == 'w' and [r['name'] for r in snoop['removed']] == ['H3'], snoop['removed']
    assert snoop['n_points'] == 5 and snoop['dof'] == 8, (snoop['n_points'], snoop['dof'])
    assert snoop['sigma0_mm'] is None and 0.3 < snoop['variance_factor'] < 2.0 and snoop['global_test']['passed']
    removed_text = page.inner_text('#helmert-removed')
    assert '已剔除 1 个公共点：H3' in removed_text, removed_text
    assert page.inner_text('#helmert-test-head') == 'max|w|'
    zs = [abs(snoop['parameters'][k] - v) / snoop['sigma'][k] for k, v in zip(('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'ds'), true.values)]
    page.locator('#helmert-block').screenshot(path=str(out / 'helmert-snoop-panel.png'))
    page.locator('#helmert-removed').scroll_into_view_if_needed()
    page.locator('#helmert-result').screenshot(path=str(out / 'helmert-snoop-result.png'))
    # built-in EPSG library: Beijing 1954 → WGS 84 (1) is valid in the Ordos basin only and ends on another ellipsoid:
    # the preview must say both; the time-dependent ITRF entry needs (and gets) a coordinate epoch
    page.wait_for_function('window.ctrlnetHelmertLibrary')
    lib_count = page.evaluate('window.ctrlnetHelmertLibrary')
    assert lib_count == 22, lib_count
    page.select_option('#helmert-library', '15918')
    lib_info = page.inner_text('#helmert-library-info')
    assert 'Ordos' in lib_info and 'EPSG Dataset v12.029' in lib_info and '按 EPSG 区域多边形 3466 判断' in lib_info, lib_info
    assert page.is_hidden('#helmert-library-epoch-label')
    page.evaluate('window.ctrlnetHelmertPreview = null')
    page.click('#helmert-library-apply')
    page.wait_for_function('window.ctrlnetHelmertPreview')
    lib_prev = page.evaluate('window.ctrlnetHelmertPreview')
    assert lib_prev['record']['library']['epsg'] == 'EPSG:15918'
    assert any('适用区域' in w for w in lib_prev['warnings']), lib_prev['warnings']
    lib_status = page.inner_text('#helmert-status')
    assert lib_status.startswith('EPSG:15918 预览') and '适用区域' in lib_status, lib_status
    page.locator('#helmert-block').screenshot(path=str(out / 'helmert-library-panel.png'))
    page.locator('#helmert-status').scroll_into_view_if_needed()
    page.locator('#helmert-status').screenshot(path=str(out / 'helmert-library-status.png'))
    # same parameters with a target CRS in another projection/zone (UTM 49N, WGS 84): E/N jump by >100 km, the
    # reported horizontal shift must not change, and the target-ellipsoid warning must go away
    page.fill('#helmert-target-crs', 'EPSG:32649')
    page.evaluate('window.ctrlnetHelmertPreview = null')
    page.click('#helmert-library-apply')
    page.wait_for_function('window.ctrlnetHelmertPreview')
    utm_prev = page.evaluate('window.ctrlnetHelmertPreview')
    assert utm_prev['record']['target_crs'] == 'EPSG:32649'
    assert max(abs(r['dE_m']) for r in utm_prev['rows']) > 1e5, [r['dE_m'] for r in utm_prev['rows']]
    assert abs(utm_prev['max_horizontal_shift_m'] - lib_prev['max_horizontal_shift_m']) < 1e-6
    assert not any('目标 CRS' in w for w in utm_prev['warnings']) and any('目标 CRS' in w for w in lib_prev['warnings'])
    utm_status = page.inner_text('#helmert-status')
    assert '（EPSG:4547 → EPSG:32649）' in utm_status and f"{utm_prev['max_horizontal_shift_m']:.3f} m" in utm_status, utm_status
    cells = page.eval_on_selector_all('#helmert-preview-rows tr', 'els => els.map(e => e.children[1].textContent)')
    assert cells == [f"{r['shift_m']:.3f}" for r in utm_prev['rows']], cells
    page.locator('#helmert-preview').scroll_into_view_if_needed()
    page.locator('#helmert-preview').screenshot(path=str(out / 'helmert-target-zone-preview.png'))
    page.locator('#helmert-status').screenshot(path=str(out / 'helmert-target-zone-status.png'))
    page.fill('#helmert-target-crs', '')
    page.select_option('#helmert-library', '7790')
    assert page.is_visible('#helmert-library-epoch-label')
    page.fill('#helmert-library-epoch', '2026.0')
    page.evaluate('window.ctrlnetHelmertPreview = null')
    page.click('#helmert-library-apply')
    page.wait_for_function('window.ctrlnetHelmertPreview')
    itrf_prev = page.evaluate('window.ctrlnetHelmertPreview')
    assert itrf_prev['record']['epoch'] == 2026.0 and itrf_prev['record']['library']['epsg'] == 'EPSG:7790'
    library = {'count': lib_count, 'info': lib_info, 'ordos_preview_warnings': lib_prev['warnings'],
               'ordos_preview_max_shift_m': lib_prev['max_horizontal_shift_m'],
               'itrf_7790_epoch_2026_max_shift_m': itrf_prev['max_horizontal_shift_m'],
               'itrf_7790_warnings': itrf_prev['warnings'],
               'ordos_to_utm49_max_shift_m': utm_prev['max_horizontal_shift_m'],
               'ordos_to_utm49_max_abs_dE_m': max(abs(r['dE_m']) for r in utm_prev['rows']),
               'ordos_to_utm49_warnings': utm_prev['warnings']}
    return {'library': library, 'parameters': {k: p[k] for k in ('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'ds')}, 'sigma': est['sigma'],
            'true': dict(zip(('tx', 'ty', 'tz', 'rx', 'ry', 'rz', 'ds'), true.values.tolist())),
            'sigma0_mm': est['sigma0_mm'], 'dof': est['dof'], 'max_z': max(z),
            'preview_max_shift_m': prev['max_horizontal_shift_m'], 'status': status,
            'snooping': {'removed': snoop['removed'], 'variance_factor': snoop['variance_factor'], 'dof': snoop['dof'],
                         'test_critical': snoop['test_critical'], 'global_test': snoop['global_test'],
                         'max_z_after_removal': max(zs), 'removed_text': removed_text}}


def exports(page, base, kind):
    sizes = {}
    for fid in ('measured-md', 'measured-csv', 'measured-obs-csv', 'measured-geojson', 'measured-dxf'):
        resp = page.request.get(base + page.get_attribute('#' + fid, 'href'))
        assert resp.ok, (kind, fid, resp.status)
        body = resp.body()
        sizes[fid] = len(body)
        (out / f'{kind}-{fid}.txt').write_bytes(body)
    return sizes


with tempfile.TemporaryDirectory(prefix='ctrlnet-netproj-') as temp, sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=chrome_executable(), args=['--no-sandbox'])
    for kind in ('gnss', 'leveling', 'mixed', 'hybrid'):
        db = Path(temp) / f'{kind}.sqlite'
        created = build_hybrid(db, seed=7, blunder=('L34', 0.030)) if kind == 'hybrid' else build(kind, db)
        env = dict(os.environ, CTRLNET_DB=str(db), CTRLNET_THESIS_DB=str(Path(temp) / f'{kind}-eng.sqlite'),
                   PYTHONPATH=str(ROOT / 'src') + os.pathsep + os.environ.get('PYTHONPATH', ''))
        port = _free_port()
        base = f'http://127.0.0.1:{port}'
        server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ctrlnet.webmap.app:app', '--host', '127.0.0.1',
                                   '--port', str(port), '--log-level', 'error'], env=env)
        try:
            _wait_server(base + '/api/health')
            page = browser.new_page(viewport={'width': 1440, 'height': 1000})
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            rec = {'created': {k: created.get(k) for k in ('observations', 'fixed', 'fixed_h', 'fixed_3d')}}
            if kind == 'leveling':
                field = out / 'leveling_blunder.csv'
                field.write_text('type,id,from,to,value,sigma_mm\nleveling,AB,A,B,10.549,6\n', encoding='utf-8')
                page.goto(base + '/', wait_until='networkidle')
                page.wait_for_function('window.ctrlnetReady')
                page.locator('#measured-panel').scroll_into_view_if_needed()
                page.click('#measured-import summary')
                page.set_input_files('#measured-file', str(field))
                page.click('#measured-import-run')
                page.wait_for_function('window.ctrlnetMeasuredImport')
                imp = page.evaluate('window.ctrlnetMeasuredImport')
                assert imp['updated'] == 1 and imp['added'] == 0, imp
                rec['import'] = {k: imp[k] for k in ('imported', 'updated', 'added', 'version')}
            data = run_hybrid(page, base) if kind == 'hybrid' else run_panel(page, base)
            sections = page.eval_on_selector_all('#measured-summary dt.measured-section', 'els => els.map(e => e.textContent)')
            groups = page.eval_on_selector_all('#measured-obs tr.measured-group', 'els => els.map(e => e.textContent)')
            rows = page.eval_on_selector_all('#measured-obs tr:not(.measured-group)', 'els => els.map(e => [...e.children].map(c => c.textContent))')
            status = page.inner_text('#measured-status')
            comps = data.get('components') or []
            if kind == 'gnss':
                c = comps[0]
                assert data['network_types'] == ['gnss3d'] and sections == ['GNSS 三维网'] and len(rows) == 13
                assert c['dof'] == 27 and round(c['sigma0_hat'] ** 2, 4) == 0.6135, c['sigma0_hat']
                assert rows[0][0] == 'AC A→C' and rows[0][1].count('/') == 2 and rows[0][1].endswith('mm')
                rec['measured'] = {'dof': c['dof'], 'sigma0_hat': c['sigma0_hat'], 'vtpv': c['vtpv'],
                                   'C_XYZ': [p for p in c['points'] if p['name'] == 'C'][0]['X']}
            elif kind == 'leveling':
                c = comps[0]
                assert sections == ['水准网（高程）'] and len(rows) == 6
                assert c['snooping']['removed'] == ['AB'], c['snooping']
                ab = [r for r in rows if r[0].startswith('AB ')][0]
                assert ab[-1] == '已剔除', ab
                rec['measured'] = {'removed': c['snooping']['removed'], 'dof': c['dof'], 'sigma0_hat': c['sigma0_hat'],
                                   'initial_chi2_passed': c['global_test_initial']['passed'],
                                   'H': {p['name']: p['H'] for p in c['points']}}
            elif kind == 'hybrid':
                assert data['network_type'] == 'hybrid' and sections == ['联合平差（平面 + 水准 + GNSS 三维）']
                assert groups == ['距离', '角度', '水准高差', 'GNSS 三维基线'] and len(rows) == 21, (groups, len(rows))
                assert data['snooping']['removed'] == ['L34'] and data['global_test']['passed'], data['snooping']
                assert [r for r in rows if r[0].startswith('L34 ')][0][-1] == '已剔除'
                summary_text = page.inner_text('#measured-summary')
                assert 'zeta0_m' in summary_text and 'EPSG:32650 / plane' in summary_text, summary_text
                assert '可靠性' in summary_text and 'δ0' in summary_text and 'Baarda 1968' in summary_text, summary_text
                assert page.locator('#measured-reliab-alpha').count() and page.locator('#measured-reliab-power').count()
                P = {p['name']: p for p in data['points']}
                rec['measured'] = {'dof': data['dof'], 'sigma0_hat': data['sigma0_hat'], 'removed': data['snooping']['removed'],
                                   'w_removed': data['snooping']['history'][0]['statistic'],
                                   'chi2_initial': data['global_test_initial']['statistic'],
                                   'chi2_final': data['global_test']['statistic'],
                                   'zeta': {z['name']: [z['value'], z['sigma']] for z in data['zeta']},
                                   'P6_H': P['P6']['H'], 'P6_sigma_H_mm': P['P6']['sigma_H_mm']}
                # joint design pre-analysis (no observed values used) from the same panel
                page.evaluate('window.ctrlnetHybridDesign = null')
                page.click('#hybrid-design-run')
                page.wait_for_function('window.ctrlnetHybridDesign && !document.querySelector("#hybrid-design-result").hidden')
                des = page.evaluate('window.ctrlnetHybridDesign')
                ds = des['summary']
                assert ds['dof'] == 19 and round(ds['min_r_i'], 3) == 0.202 and round(ds['max_sigma_H_mm'], 2) == 2.65, ds
                drows = page.eval_on_selector_all('#hybrid-design-obs tr', 'els => els.map(e => [...e.children].map(c => c.textContent))')
                assert len(drows) == 21 and any(r[0].startswith('L46 ') and r[3] == '15.9 mm' for r in drows), drows[:3]
                dsum = page.inner_text('#hybrid-design-summary')
                assert '最大 MDB · GNSS 三维基线' in dsum and 'σ zeta0_m' in dsum, dsum
                assert '外部' in dsum and 'δ0' in dsum, dsum
                assert any(r[0].startswith('L46 ') and len(r) >= 5 and r[4] not in ('', '—') for r in drows), drows[:3]
                md_href = page.get_attribute('#hybrid-design-md', 'href')
                assert '联合设计：观测可靠性' in page.request.get(base + md_href).text()
                page.locator('#hybrid-design-result').screenshot(path=str(out / 'hybrid-design-panel.png'))
                rec['design'] = {k: ds[k] for k in ('dof', 'n_rows', 'max_mp_mm', 'max_sigma_H_mm', 'min_r_i', 'max_mdb_by_kind')}
            else:
                assert data['network_types'] == ['planar', 'leveling'] and sections == ['平面网', '水准网（高程）']
                assert groups == ['平面网', '水准网（高程）'] and len(rows) == 19 + 6
                assert data['snooping']['removed'] == ['QTR'] and data['dof'] == 12
                lev = comps[0]
                h = {p['name']: p['H'] for p in lev['points']}
                assert abs(h['R'] - 448.1087) < 1e-4 and abs(h['S'] - 453.4685) < 1e-4 and abs(h['T'] - 444.9436) < 1e-4
                rec['measured'] = {'planar_dof': data['dof'], 'planar_sigma0_hat': data['sigma0_hat'],
                                   'removed': data['snooping']['removed'],
                                   'RST_usft': {p['name']: [p['E'] / US_FT, p['N'] / US_FT] for p in data['points']},
                                   'leveling_dof': lev['dof'], 'leveling_sigma0_hat': lev['sigma0_hat'], 'H': h}
            rec['sections'], rec['rows'], rec['status'] = sections, len(rows), status
            # map: lines per network kind, control points, top statistics
            layers = page.request.get(base + '/api/layers?terrain=false&scenario=base').json()
            obs_layer = next(l for l in layers['layers'] if l['id'] == 'observations')['geojson']['features']
            pts_layer = next(l for l in layers['layers'] if l['id'] == 'points')['geojson']['features']
            line_kinds = {}
            for f in obs_layer:
                line_kinds[f['properties']['kind']] = line_kinds.get(f['properties']['kind'], 0) + 1
            fixed = sorted(f['properties']['name'] for f in pts_layer if f['properties']['fixed'])
            top = page.inner_text('#top-stats')
            expect = {'hybrid': ({'distance': 4, 'angle': 8, 'leveling': 6, 'gnss3d': 7}, ['P1'], '最大 σH'),
                      'gnss': ({'gnss3d': 13}, ['A', 'B'], '最大 σ3D'),
                      'leveling': ({'leveling': 6}, ['A'], '最大 σH'),
                      'mixed': ({'distance': 6, 'angle': 24, 'leveling': 6}, ['Q'], '最大 σH')}[kind]
            assert line_kinds == expect[0], line_kinds
            assert fixed == expect[1], fixed
            assert expect[2] in top and ('最大 mp' in top) == (kind == 'mixed'), top
            if kind == 'hybrid':
                assert '最大 σ3D' in top and 'mp 无法计算' in top, top
            rec['map'] = {'line_kinds': line_kinds, 'fixed': fixed, 'top_stats': top.replace('\n', ' ')}
            # click one non-planar line and read the inspector
            target = 'gnss3d' if kind in ('gnss', 'hybrid') else 'leveling'
            page.evaluate("""kind => { const map = window.ctrlnetMap || null; let hit = null;
                document.querySelectorAll('path.leaflet-interactive').forEach(el => {
                  if (!hit && el.getAttribute('stroke') === (kind === 'gnss3d' ? '#c084fc' : '#f59e0b')) hit = el; });
                if (hit) hit.dispatchEvent(new MouseEvent('click', {bubbles: true})); return !!hit; }""", target)
            page.wait_for_function('document.querySelector("#inspector").textContent.includes("r_i / MDB")', timeout=10000)
            insp = page.inner_text('#inspector')
            assert ('ΔX / ΔY / ΔZ' in insp) if kind in ('gnss', 'hybrid') else ('高差 dh' in insp), insp
            rec['inspector'] = insp.replace('\n', ' ')[:200]
            page.screenshot(path=str(out / f'{kind}-inspector.png'))
            rec['exports'] = exports(page, base, kind)
            md = (out / f'{kind}-measured-md.txt').read_text(encoding='utf-8')
            assert ('## 水准网（高程）' in md) or ('## GNSS 三维网' in md) or ('联合平差报告' in md), md[:400]
            report = page.request.get(base + '/api/report?scenario=base')
            rec['report_status'] = report.status
            assert report.ok, report.status
            docx = page.request.get(base + '/api/report?scenario=base&format=docx')
            assert docx.ok and docx.body()[:2] == b'PK', (kind, docx.status)
            (out / f'{kind}-report.docx').write_bytes(docx.body())
            rec['report_docx_bytes'] = len(docx.body())
            if kind == 'hybrid':  # header PDF button: real download through the browser
                page.fill('#measured-tolerance', '5mm+0ppm')  # the report's ellipse section checks the panel tolerance
                page.dispatch_event('#measured-tolerance', 'change')
                _pick_conf(page, '99')  # …at the panel's ellipse confidence level
                href = page.get_attribute('#report-pdf', 'href')
                assert 'confidence=99' in href, href
                assert 'measured_model=hybrid' in href and 'measured_zeta=plane' in href, href
                assert 'tolerance=5mm%2B0ppm' in href, href
                # the report's closure section follows the closure panel: 二等 (4√L) flags the L34 loop
                page.evaluate('''() => { const g = document.getElementById("closure-grade"); g.value = "2";
                    g.dispatchEvent(new Event("change", {bubbles: true})); }''')
                href = page.get_attribute('#report-pdf', 'href')
                assert 'closure_grade=2' in href and 'confidence=99' in href, href
                with page.expect_download(timeout=180000) as dl:
                    page.click('#report-pdf')
                pdf = out / 'hybrid-report.pdf'
                dl.value.save_as(str(pdf))
                assert pdf.read_bytes()[:5] == b'%PDF-'
                rec['pdf'] = {'bytes': pdf.stat().st_size, 'filename': dl.value.suggested_filename}
                docx_href = page.get_attribute('#report-docx', 'href')
                assert 'format=docx' in docx_href and 'confidence=99' in docx_href and 'closure_grade=2' in docx_href, docx_href
                docx_dl = page.request.get(base + docx_href)
                assert docx_dl.ok and docx_dl.body()[:2] == b'PK'
                (out / 'hybrid-report.docx').write_bytes(docx_dl.body())
                rec['docx'] = {'bytes': len(docx_dl.body()), 'href': docx_href}
                if shutil.which('pdftotext'):
                    text = subprocess.run(['pdftotext', str(pdf), '-'], capture_output=True, text=True).stdout
                    assert '控制网设计报告（' in text and '目录' in text and '联合平差' in text, text[:300]
                    assert '联合设计精度' in text, 'hybrid design section missing in PDF'
                    assert '实测平差失败' not in text
                    rec['pdf']['pages'] = text.count('\f')
                    toc = subprocess.run(['pdftotext', '-layout', '-f', '2', '-l', '2', str(pdf), '-'],
                                         capture_output=True, text=True).stdout
                    entries = [ln.strip() for ln in toc.splitlines() if re.match(r'^\s*\d+\. ', ln)]
                    numbered = [ln for ln in entries if re.search(r'\s(\d+)$', ln)]
                    assert '目录' in toc and len(entries) >= 10 and numbered == entries, toc
                    nums = [int(re.search(r'(\d+)$', ln).group(1)) for ln in entries]
                    assert nums == sorted(nums) and nums[0] >= 3 and nums[-1] <= rec['pdf']['pages'], nums
                    # the design subsection sits in §5: its page must be the stated §5 page or later
                    sec5 = next(n for ln, n in zip(entries, nums) if ln.startswith('5. '))
                    design_page = next(i + 1 for i, pg in enumerate(text.split('\f')) if '联合设计精度（平面' in pg)
                    assert sec5 <= design_page <= nums[5], (sec5, design_page, nums)
                    rec['pdf']['toc'] = entries
                    # error-ellipse subsection of §12: table + verdict + SVG plot, inside §12's page range
                    pages = text.split('\f')
                    ell_page = next(i + 1 for i, pg in enumerate(pages) if re.search(r'12\.\d+\s*误差椭圆与相对精度', pg))
                    plot_page = next(i + 1 for i, pg in enumerate(pages) if re.search(r'(?<!先验)误差椭圆网图', pg))
                    sec12 = next(n for ln, n in zip(entries, nums) if ln.startswith('12. '))
                    sec13 = next(n for ln, n in zip(entries, nums) if ln.startswith('13. '))
                    assert sec12 <= ell_page <= plot_page <= sec13, (sec12, ell_page, plot_page, sec13)
                    flat = text.replace('\n', '')
                    m12 = re.search(r'12\.\d+\s*误差椭圆与相对精度', flat)
                    verdict = re.search(r'相对精度限差 5 mm \+ 0 ppm.*?检核 (\d+) 条.(全部通过|超限 (\d+) 条)', flat[m12.start():])
                    assert verdict, 'tolerance verdict missing in PDF'
                    # a-priori (design) ellipse subsection of §5: table + a-priori verdict + SVG plot, before §6
                    sec6 = nums[5]
                    dsec_page = next(i + 1 for i, pg in enumerate(pages) if '先验误差椭圆与相对精度' in pg.replace('\n', ''))
                    dplot_page = next(i + 1 for i, pg in enumerate(pages) if '先验误差椭圆网图' in pg.replace('\n', ''))
                    assert sec5 <= dsec_page <= dplot_page <= sec6, (sec5, dsec_page, dplot_page, sec6)
                    md5 = flat.index('先验误差椭圆与相对精度')
                    dverdict = re.search(r'相对精度限差 5 mm \+ 0 ppm.*?检核 (\d+) 条.(全部通过|超限 (\d+) 条)', flat[md5:])
                    assert dverdict and flat.index(dverdict.group(0), md5) < m12.start(), 'a-priori verdict missing in §5'
                    assert '（99% 长半轴' in verdict.group(0) and '（99% 长半轴' in dverdict.group(0), (verdict, dverdict)
                    assert '99% 置信椭圆按验后' in flat and '99% 置信椭圆先验' in flat and '99% 二维椭圆系数' in flat
                    # §12 closure subsection (pre-adjustment), inside §12's pages, at 二等 with the L34 loop over the limit
                    cl_page = next(i + 1 for i, pg in enumerate(pages) if re.search(r'12\.\d+\s*闭合差检核（平差前）', pg.replace('\n', '')))
                    assert sec12 <= cl_page <= sec13, (sec12, cl_page, sec13)
                    mcl = re.search(r'12\.\d+\s*闭合差检核（平差前）', flat)
                    cl_text = flat[mcl.start():mcl.start() + 3000]
                    assert '水准网（二等 ±4√L mm）' in cl_text and '1 项超限' in cl_text and 'GNSS 三维网' in cl_text, cl_text[:600]
                    assert '--closure-grade 2' in flat
                    rec['pdf']['closures'] = {'section_page': cl_page, 'heading': mcl.group(0)}
                    rec['pdf']['ellipses'] = {'section_page': ell_page, 'plot_page': plot_page, 'sec12': sec12,
                                              'sec13': sec13, 'verdict': verdict.group(0)}
                    rec['pdf']['design_ellipses'] = {'section_page': dsec_page, 'plot_page': dplot_page, 'sec5': sec5,
                                                     'sec6': sec6, 'verdict': dverdict.group(0)}
                    subprocess.run(['pdftoppm', '-r', '60', '-png', '-f', str(dplot_page), '-l', str(dplot_page), str(pdf),
                                    str(out / 'hybrid-report-design-ellipses')], check=True)
                    subprocess.run(['pdftoppm', '-r', '60', '-png', '-f', str(plot_page), '-l', str(plot_page), str(pdf),
                                    str(out / 'hybrid-report-ellipses')], check=True)
                if shutil.which('pdftoppm'):
                    subprocess.run(['pdftoppm', '-r', '60', '-png', '-f', '1', '-l', '3', str(pdf), str(out / 'hybrid-report-page')], check=True)
            if kind == 'hybrid':
                page.fill('#measured-tolerance', '')
                page.dispatch_event('#measured-tolerance', 'change')
                _pick_conf(page, '95')
            if kind == 'hybrid':  # geoid grid: upload a GTX through the panel, then zeta = grid
                gtx = out / 'hybrid_plane_grid.gtx'
                write_gtx(hyb_plane_grid(), gtx)
                page.locator('#geoid-import summary').click()
                page.wait_for_function('window.ctrlnetGeoid !== undefined')
                page.evaluate('window.ctrlnetGeoid = undefined')
                page.set_input_files('#geoid-file', str(gtx))
                page.click('#geoid-import-run')
                page.wait_for_function('window.ctrlnetGeoid && (window.ctrlnetGeoid.grid || window.ctrlnetGeoid.error)')
                geo = page.evaluate('window.ctrlnetGeoid')
                assert geo.get('grid'), geo
                gstatus = page.inner_text('#geoid-status')
                assert '工程点 6/6 可内插' in gstatus and 'hybrid_plane_grid.gtx' in gstatus, gstatus
                page.locator('#geoid-import').screenshot(path=str(out / 'hybrid-geoid-import.png'))
                page.select_option('#measured-zeta', 'grid')
                page.evaluate('window.ctrlnetMeasured = null')
                page.click('#measured-run')
                page.wait_for_function('window.ctrlnetMeasured && !document.querySelector("#measured-result").hidden')
                gd = page.evaluate('window.ctrlnetMeasured')
                assert gd['zeta_model'] == 'grid' and gd['zeta_grid']['name'] == 'hybrid_plane_grid', gd.get('zeta_grid')
                assert gd['snooping']['removed'] == ['L34'] and gd['dof'] == 21 and gd['zeta'] == [], gd['snooping']
                gtext = page.inner_text('#measured-result')
                assert 'ζ 格网' in gtext and 'hybrid_plane_grid（13×13）' in gtext, gtext
                rec['geoid'] = {'grid': {k: geo['grid'][k] for k in ('nrows', 'ncols', 'lat_min', 'lat_max', 'lon_min', 'lon_max')},
                                'status': gstatus, 'dof': gd['dof'], 'sigma0_hat': gd['sigma0_hat'],
                                'removed': gd['snooping']['removed']}
                page.locator('#measured-panel').screenshot(path=str(out / 'hybrid-grid-measured-panel.png'))
            rec['robust'] = check_robust(page, base, kind)
            if kind == 'hybrid':
                rec['vce'] = check_vce(page, base)
                rec['hybrid_leveling_datum'] = check_hybrid_leveling_datum(page, base)
            rec['closures'] = check_closures(page, base, kind)
            rec['china_crs'] = check_china_crs(page, base)
            rec['project_crs'] = check_project_crs(page, base)
            if kind in ('gnss', 'mixed', 'hybrid'):
                rec['ellipses'] = check_ellipses(page, kind)
                rec['design_ellipses'] = check_design_ellipses(page, kind)
                rec['confidence99'] = check_confidence(page, kind)
            page.locator('#measured-panel').screenshot(path=str(out / f'{kind}-measured-panel.png'))
            page.screenshot(path=str(out / f'{kind}-dashboard.png'), full_page=False)
            assert not errors, errors
            rec['page_errors'] = errors
            summary[kind] = rec
            page.close()
        finally:
            server.terminate()
            server.wait(timeout=20)
    summary['reduction'] = run_reduction(browser, temp)
    summary['gridshift'] = run_gridshift(browser, temp)
    browser.close()

(out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float), encoding='utf-8')
print(json.dumps(summary, ensure_ascii=False, indent=1, default=float))
print('network projects e2e OK')
