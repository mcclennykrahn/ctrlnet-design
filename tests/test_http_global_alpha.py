"""HTTP global significance must reach separate/hybrid engines and cached exports."""
import pytest
from fastapi.testclient import TestClient
from test_measured import _simulated_project
from mixed_fixtures import build
from ctrlnet.webmap.app import create_app


@pytest.mark.parametrize('kind,model', [('planar', 'separate'), ('mixed', 'separate'), ('mixed', 'hybrid')])
def test_global_policy_and_cache(tmp_path, kind, model):
    path = tmp_path / 'global.sqlite'
    if kind == 'planar':
        _simulated_project(path, blunder_m=0)
    else:
        build(kind, path)
    with TestClient(create_app(path, thesis_db=tmp_path / 't.sqlite')) as client:
        params = {'model': model, 'max_remove': 0, 'alpha': 0.002}
        default = client.get('/api/adjust/measured', params=params)
        custom_params = {**params, 'global_alpha': 0.1}
        custom = client.get('/api/adjust/measured', params=custom_params)
        assert default.status_code == custom.status_code == 200
        baseline, changed = default.json(), custom.json()
        for before, after in zip([baseline, *baseline.get('components', [])],
                                 [changed, *changed.get('components', [])]):
            for key in ('global_test_initial', 'global_test'):
                assert before[key]['alpha'] == 0.05
                assert after[key]['alpha'] == 0.1
                assert after[key]['critical_value'] < before[key]['critical_value']
                assert after[key]['statistic'] == before[key]['statistic']
            assert before['snooping'] == after['snooping']
        assert client.get('/api/adjust/measured', params=params).json() == baseline
        assert client.get('/api/adjust/measured', params=custom_params).json() == changed
        md = client.get('/api/adjust/measured', params={**custom_params, 'format': 'md'})
        assert md.status_code == 200 and 'α = 0.1' in md.text


@pytest.mark.parametrize('value', ['0', '-0.1', '0.5', 'nan', 'inf', '-inf', '1e-20', 'bad'])
def test_invalid_global_alpha(tmp_path, value):
    path = _simulated_project(tmp_path / 'invalid.sqlite')
    with TestClient(create_app(path, thesis_db=tmp_path / 't.sqlite')) as client:
        assert client.get('/api/adjust/measured', params={'global_alpha': value}).status_code == 422
