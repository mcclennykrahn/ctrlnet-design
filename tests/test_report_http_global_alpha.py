"""HTTP full reports retain significance through rendering and cached variants."""
import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app
from mixed_fixtures import build


@pytest.mark.parametrize('model', ['separate', 'hybrid'])
@pytest.mark.parametrize('fmt', ['html', 'md'])
def test_http_report_global_alpha(tmp_path, model, fmt):
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    with TestClient(create_app(db, thesis_db=tmp_path / 'thesis.sqlite')) as client:
        def download(alpha=None):
            params = dict(format=fmt, measured_model=model, max_remove=0)
            if alpha is not None:
                params['global_alpha'] = alpha
            response = client.get('/api/report', params=params)
            assert response.status_code == 200, response.text[:500]
            return response.text
        default = download()
        outputs = {}
        for alpha in (0.1, 0.01):
            text = download(alpha)
            assert f'--measured-global-alpha {alpha}' in text
            assert f'α = {alpha}' in text
            assert '--measured-max-remove 0' in text
            assert text != default
            outputs[alpha] = text
        for alpha, text in reversed(list(outputs.items())):
            assert download(alpha) == text
        assert download() == default == download(0.05)
        assert '--measured-global-alpha' not in default


@pytest.mark.parametrize('alpha', ['0', '-0.1', '0.5', 'nan', 'inf', '1e-20', 'invalid'])
def test_http_report_invalid_global_alpha(tmp_path, alpha):
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    with TestClient(create_app(db, thesis_db=tmp_path / 'thesis.sqlite')) as client:
        assert client.get('/api/report', params={'global_alpha': alpha}).status_code == 422


@pytest.mark.parametrize('model', ['separate', 'hybrid'])
def test_http_docx_global_alpha(tmp_path, model):
    import io
    import zipfile
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    with TestClient(create_app(db, thesis_db=tmp_path / 'thesis.sqlite')) as client:
        for alpha in (0.1, 0.01, 0.05):
            response = client.get('/api/report', params={
                'format': 'docx', 'measured_model': model, 'global_alpha': alpha, 'max_remove': 0,
            })
            assert response.status_code == 200
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                xml = archive.read('word/document.xml').decode('utf-8')
            assert f'α = {alpha}' in xml
            if alpha != 0.05:
                assert f'--measured-global-alpha {alpha}' in xml
            else:
                assert '--measured-global-alpha' not in xml
