"""Report output must use the requested snooping policy, including cached downloads."""
import pytest
from fastapi.testclient import TestClient
from test_measured import _simulated_project
from ctrlnet.reportgen import _measured_for_report, build_report
from ctrlnet.webmap.app import create_app


def test_report_measured_policy(tmp_path):
    db = _simulated_project(tmp_path / 'm.sqlite')
    for limit, removed in ((0, []), (1, ['d3']), (None, ['d3'])):
        result, note = _measured_for_report(db, 'base', 'on', 'w', max_remove=limit)
        assert not note
        assert result['snooping']['removed'] == removed
    data = build_report(db, out_dir=tmp_path / 'report', measured='on', max_remove=0)
    assert data['measured']['snooping']['removed'] == []
    assert '--measured-max-remove 0' in data['markdown']


@pytest.mark.parametrize('fmt', ['html', 'md'])
def test_report_download_cap_and_cache(tmp_path, fmt):
    db = _simulated_project(tmp_path / 'm.sqlite')
    with TestClient(create_app(db, thesis_db=tmp_path / 't.sqlite')) as client:
        def get(limit):
            params = {'format': fmt}
            if limit is not None:
                params['max_remove'] = limit
            response = client.get('/api/report', params=params)
            assert response.status_code == 200, response.text[:300]
            return response.content
        default = get(None)
        zero = get(0)
        assert zero != default
        one = get(1)
        assert one != zero
        assert get(1) == one
        assert get(0) == zero
        assert get(None) == default
        assert client.get('/api/report', params={'max_remove': -1}).status_code == 422
        assert client.get('/api/report', params={'max_remove': '1.5'}).status_code == 422


@pytest.mark.parametrize('limit', [-1, True, 1.5])
def test_invalid_report_cap_is_not_silently_skipped(tmp_path, limit):
    db = _simulated_project(tmp_path / 'm.sqlite')
    with pytest.raises(ValueError, match='max_remove'):
        build_report(db, out_dir=tmp_path / 'out', max_remove=limit)


def test_report_cli_preserves_zero_and_rejects_negative(tmp_path):
    from ctrlnet.reportgen import main
    db = _simulated_project(tmp_path / 'm.sqlite')
    out = tmp_path / 'report'
    assert main(['--project', str(db), '--out', str(out),
                 '--measured', 'on', '--measured-max-remove', '0']) == 0
    text = (out / 'design_report.md').read_text(encoding='utf-8')
    assert '--measured-max-remove 0' in text
    assert '剔除：无' in text
    assert main(['--project', str(db), '--out', str(out),
                 '--measured-max-remove', '-1']) == 1
