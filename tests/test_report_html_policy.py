"""HTML downloads must preserve measured policies and distinguish cached variants."""
import pytest
from fastapi.testclient import TestClient

from ctrlnet.fieldio import create_project
from ctrlnet.store import save_project
from ctrlnet.webmap.app import create_app
from mixed_fixtures import gnss_files
from test_repeats import _payload


@pytest.mark.parametrize('policy', ['repeats', 'joint_snooping'])
def test_html_measured_policy_and_cache(tmp_path, policy):
    db = tmp_path / 'policy.sqlite'
    if policy == 'repeats':
        save_project(db, _payload())
        values = ['mean', 'individual']
        markers = ['--measured-repeats mean', '--measured-repeats individual']
    else:
        points, observations = gnss_files()
        create_project(db, points, observations_text=observations)
        values = ['chi2', 'f']
        markers = ['--measured-joint-snooping chi2', '--measured-joint-snooping f']
    with TestClient(create_app(db, thesis_db=tmp_path / 'thesis.sqlite')) as client:
        def download(fmt, value=None):
            params = {'format': fmt, 'max_remove': 0}
            if value is not None:
                params[policy] = value
            response = client.get('/api/report', params=params)
            assert response.status_code == 200, response.text[:500]
            return response.text

        default = download('html')
        outputs = []
        for value, marker in zip(values, markers):
            html = download('html', value)
            md = download('md', value)
            assert marker in html and marker in md
            assert '--measured-max-remove 0' in html
            assert marker not in default
            outputs.append(html)
        assert outputs[0] != outputs[1]
        # Repeat requests in reverse order: each cached variant keeps its own policy.
        for value, expected in reversed(list(zip(values, outputs))):
            assert download('html', value) == expected
        assert download('html') == default
