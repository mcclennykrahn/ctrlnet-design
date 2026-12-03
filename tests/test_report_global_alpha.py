"""Full-report significance and its executable reproduction command agree."""
import shlex

import pytest

from ctrlnet.measured import MeasuredDataError
from ctrlnet.reportgen import build_report, main, render_html_report, write_report
from mixed_fixtures import build
from test_measured import _simulated_project


@pytest.mark.parametrize('model', ['separate', 'hybrid'])
def test_report_global_policy(tmp_path, model):
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    baseline = build_report(db, out_dir=tmp_path / 'default', measured='on', measured_model=model, max_remove=0)
    custom = build_report(db, out_dir=tmp_path / 'custom', measured='on', measured_model=model,
                          max_remove=0, global_alpha=0.1)
    before, after = baseline['measured'], custom['measured']
    for old, new in zip([before, *before.get('components', [])], [after, *after.get('components', [])]):
        for key in ('global_test_initial', 'global_test'):
            assert old[key]['alpha'] == 0.05
            assert new[key]['alpha'] == 0.1
            assert new[key]['critical_value'] < old[key]['critical_value']
            assert new[key]['statistic'] == old[key]['statistic']
        assert old['snooping'] == new['snooping']
    assert '--measured-global-alpha 0.1' in custom['markdown']
    assert '--measured-global-alpha' not in baseline['markdown']
    # Replay the actual emitted command through the report CLI, without a shell.
    command = next(line for line in custom['markdown'].splitlines() if line.startswith('.venv/bin/python -m ctrlnet.report '))
    args = shlex.split(command)[3:]
    args[args.index('--out') + 1] = str(tmp_path / 'replay')
    assert main([*args, '--no-docx']) == 0
    replay = (tmp_path / 'replay/design_report.md').read_text()
    assert '--measured-global-alpha 0.1' in replay
    assert 'α = 0.1' in replay


@pytest.mark.parametrize('value', [0, -0.1, 0.5, float('nan'), float('inf'), 1e-20])
@pytest.mark.parametrize('mode', ['auto', 'off'])
def test_invalid_global_policy_is_not_silently_skipped(tmp_path, value, mode):
    db = _simulated_project(tmp_path / 'invalid.sqlite')
    with pytest.raises(MeasuredDataError, match='global_alpha'):
        build_report(db, out_dir=tmp_path / 'out', measured=mode, global_alpha=value)


def test_report_wrappers_and_cli(tmp_path):
    db = _simulated_project(tmp_path / 'planar.sqlite', blunder_m=0)
    data = write_report(db, tmp_path / 'written', measured='on', global_alpha=0.01, docx=False)
    assert data['measured']['global_test']['alpha'] == 0.01
    assert '--measured-global-alpha 0.01' in data['html_path'].read_text()
    assert '--measured-global-alpha 0.01' in render_html_report(db, global_alpha=0.01)
    assert main(['--project', str(db), '--out', str(tmp_path / 'cli'), '--no-docx',
                 '--measured', 'on', '--measured-global-alpha', '0.01']) == 0
    assert '--measured-global-alpha 0.01' in (tmp_path / 'cli/design_report.md').read_text()
    assert main(['--project', str(db), '--out', str(tmp_path / 'bad'),
                 '--measured-global-alpha', 'nan']) == 1
