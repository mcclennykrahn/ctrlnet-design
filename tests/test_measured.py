"""Measured-observation adjustment wired into projects, CLI and web API."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.cli import main as cli_main
from ctrlnet.measured import (
    MeasuredDataError,
    adjust_measured_payload,
    measured_report_markdown,
    run_measured_adjustment,
)
from ctrlnet.model import Angle, Distance, Network, Point
from ctrlnet.robust import simulate_observations
from ctrlnet.store import save_project, snapshot

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "data" / "sample" / "demo_project.sqlite"
TRUTH = {"A": (0.0, 0.0), "B": (1000.0, 0.0), "C": (1100.0, 900.0), "D": (100.0, 1050.0),
         "E": (550.0, 450.0), "F": (-200.0, 600.0)}
FIXED = {"A", "B"}
PAIRS = [("A", "B"), ("A", "E"), ("B", "E"), ("B", "C"), ("C", "E"), ("C", "D"), ("D", "E"),
         ("D", "F"), ("F", "A"), ("F", "E"), ("A", "D"), ("B", "D")]
ANGLES = [("B", "A", "E"), ("E", "B", "C"), ("C", "E", "D"), ("D", "F", "A"), ("A", "E", "F"),
          ("E", "C", "D"), ("F", "D", "E")]


def _simulated_project(path: Path, *, blunder_m: float = 0.08, seed: int = 7) -> Path:
    """Synthetic field data: true coords -> noisy observations (+ one blunder on d3)."""
    points = [Point(n, *xy, fixed=n in FIXED) for n, xy in TRUTH.items()]
    obs = [Distance(a, b, a=0.002, b_ppm=2.0) for a, b in PAIRS]
    obs += [Angle(b, s, f, sigma_arcsec=2.0) for b, s, f in ANGLES]
    data = simulate_observations(Network(points, obs), seed=seed,
                                 blunders={3: blunder_m} if blunder_m else None, blunder_unit="absolute")
    rows = []
    for rec in data.records:
        o = rec.observation
        if isinstance(o, Distance):
            rows.append({"id": f"d{rec.index}", "kind": "distance", "from": o.frm, "to": o.to,
                         "a_m": 0.002, "b_ppm": 2.0, "value_m": float(rec.values[0])})
        else:
            rows.append({"id": f"a{rec.index}", "kind": "angle", "backsight": o.backsight, "station": o.station,
                         "foresight": o.foresight, "sigma_arcsec": 2.0, "value_deg": float(np.degrees(rec.values[0]))})
    rng = np.random.default_rng(1)  # approximate coordinates 0.5 m off for unknown points
    pts = [{"name": n, "E": x + (0 if n in FIXED else rng.normal(0, 0.5)),
            "N": y + (0 if n in FIXED else rng.normal(0, 0.5)), "fixed": n in FIXED} for n, (x, y) in TRUTH.items()]
    save_project(path, {"id": "measured-test", "name": "实测测试", "crs": "EPSG:32650",
                        "metadata": {"datum": "fixed"}, "points": pts, "observations": rows})
    return path


def test_blunder_detected_and_coordinates_recovered(tmp_path: Path):
    path = _simulated_project(tmp_path / "m.sqlite")
    result = run_measured_adjustment(path)
    assert result["mode"] == "measured" and result["converged"]
    assert result["global_test_initial"]["passed"] is False  # 80 mm blunder breaks the model
    assert result["snooping"]["removed"] == ["d3"]
    assert result["global_test"]["passed"] is True
    assert result["n_active"] == result["n_observations"] - 1
    removed = next(o for o in result["observations"] if o["id"] == "d3")
    assert removed["status"] == "removed" and removed["statistic_at_removal"] > 3.29
    assert all(o["status"] == "ok" for o in result["observations"] if o["id"] != "d3")
    for p in result["points"]:
        tx, ty = TRUTH[p["name"]]
        assert abs(p["E"] - tx) < 0.01 and abs(p["N"] - ty) < 0.01  # Gauss-Newton from 0.5 m-off start
        if not p["fixed"]:
            assert 0 < p["sigma_E_mm"] < 10 and 0 < p["sigma_N_mm"] < 10
            assert abs(p["dE_mm"]) > 1  # moved away from the approximate input
    angle = next(o for o in result["observations"] if o["kind"] == "angle")
    assert angle["unit"] == "arcsec" and angle["sigma"] == pytest.approx(2.0)
    # cached by input hash: second call returns the identical JSON
    assert run_measured_adjustment(path) == result


def test_tau_test_and_robust_option(tmp_path: Path):
    path = _simulated_project(tmp_path / "m.sqlite")
    # Pope tau critical value from the tau distribution (not a Student-t quantile): the 80 mm
    # blunder is found at the default alpha=0.001 as well.
    strict = run_measured_adjustment(path, test="tau")
    assert strict["snooping"]["removed"] == ["d3"]
    assert strict["snooping"]["critical_value"] < 4
    tau = run_measured_adjustment(path, test="tau", robust="igg3")
    assert tau["snooping"]["test"] == "tau" and tau["snooping"]["removed"] == ["d3"]
    # default engine is IRLS (exact Qv). On this network IGG-III oscillates between d3 and a
    # neighbour, so the engine falls back to Huber: d3 is the most downweighted observation,
    # not hard-rejected. The legacy engine still hard-rejects (and also smears onto d1).
    assert tau["robust"]["engine"] == "irls" and tau["robust"]["fallback"] == "huber"
    assert tau["robust"]["weights"]["d3"] < 0.2
    assert tau["robust"]["weights"]["d3"] <= min(tau["robust"]["weights"].values())
    old = run_measured_adjustment(path, test="tau", robust="igg3", robust_params={"engine": "legacy"})
    assert "d3" in old["robust"]["outliers"] and old["robust"]["weights"]["d3"] == 0.0


def test_clean_data_passes_without_removals(tmp_path: Path):
    path = _simulated_project(tmp_path / "m.sqlite", blunder_m=0.0)
    result = run_measured_adjustment(path)
    assert result["snooping"]["removed"] == [] and result["global_test"]["passed"]


def test_missing_and_unsupported_values_are_reported(tmp_path: Path):
    path = tmp_path / "bad.sqlite"
    save_project(path, {"id": "bad", "name": "bad", "points": [
        {"name": "A", "E": 0, "N": 0, "fixed": True}, {"name": "B", "E": 100, "N": 0, "fixed": True},
        {"name": "C", "E": 50, "N": 80}], "observations": [
        {"id": "d1", "kind": "distance", "from": "A", "to": "C"},
        {"id": "d2", "kind": "distance", "from": "B", "to": "C", "value_m": -1},
        {"id": "g1", "kind": "gnss", "from": "A", "to": "C", "sigma_E": 0.01, "sigma_N": 0.01}]})
    with pytest.raises(MeasuredDataError) as info:
        run_measured_adjustment(path)
    text = str(info.value)
    assert "d1: 缺少观测值" in text and "d2: 观测值无效" in text and "g1: 观测类型 'gnss' 暂不支持" in text


def test_markdown_report_sections(tmp_path: Path):
    result = run_measured_adjustment(_simulated_project(tmp_path / "m.sqlite"), robust="huber")
    md = measured_report_markdown(result)
    for heading in ("## 整体检验（χ²）", "## 粗差探测", "## 观测残差", "## 平差坐标", "## 稳健估计（Huber"):
        assert heading in md
    assert "| d3 | distance |" in md and "removed" in md


def test_design_values_warn_in_report():
    payload = snapshot(_copy_demo_path(), "s13-base")["payload"]
    result = adjust_measured_payload(payload)
    assert result["sigma0_hat"] < 1e-6  # demo values are computed from coordinates
    assert "可能是由坐标反算的设计值" in measured_report_markdown(result)


_DEMO_COPY: dict = {}


def _copy_demo_path() -> Path:
    if "path" not in _DEMO_COPY:
        import tempfile
        folder = Path(tempfile.mkdtemp(prefix="ctrlnet-measured-"))
        _DEMO_COPY["path"] = folder / "demo_project.sqlite"
        shutil.copy2(DEMO_DB, _DEMO_COPY["path"])
    return _DEMO_COPY["path"]


def test_cli_measured_json_md_and_errors(tmp_path: Path, capsys):
    path = _simulated_project(tmp_path / "m.sqlite")
    assert cli_main(["adjust", "--project", str(path), "--measured"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["snooping"]["removed"] == ["d3"]
    out = tmp_path / "r.md"
    assert cli_main(["adjust", "--project", str(path), "--measured", "--format", "md", "--test", "tau", "--out", str(out)]) == 0
    assert "Pope τ" in out.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        cli_main(["adjust", "--project", str(path), "--format", "md"])
    bad = tmp_path / "bad.sqlite"
    save_project(bad, {"id": "b", "name": "b", "points": [{"name": "A", "E": 0, "N": 0, "fixed": True},
                       {"name": "B", "E": 10, "N": 0}], "observations": [{"id": "d", "kind": "distance", "from": "A", "to": "B"}]})
    assert cli_main(["adjust", "--project", str(bad), "--measured"]) == 2
    assert "缺少观测值" in capsys.readouterr().err


def test_web_api_measured(tmp_path: Path):
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "demo_project.sqlite"
    shutil.copy2(DEMO_DB, db)
    for item in (DEMO_DB.parent).iterdir():  # DEM / registration resources resolved next to the DB
        if (item.suffix not in (".sqlite", ".db") and not item.name.endswith(("-wal", "-shm"))
                and not (tmp_path / item.name).exists()):
            (tmp_path / item.name).symlink_to(item)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        res = client.get("/api/adjust/measured", params={"scenario": "s13-base"})
        assert res.status_code == 200
        body = res.json()
        assert body["mode"] == "measured" and body["n_observations"] == 7
        md = client.get("/api/adjust/measured", params={"scenario": "s13-base", "format": "md"})
        assert md.status_code == 200 and md.text.startswith("# 实测平差报告")
        assert client.get("/api/adjust/measured", params={"test": "bogus"}).status_code == 422
        assert client.get("/api/adjust/measured", params={"scenario": "nope"}).status_code == 404
        html = client.get("/").text
        assert 'id="measured-run"' in html and 'id="measured-md"' in html


def test_zero_redundancy_is_json_safe(tmp_path: Path):
    path = tmp_path / "minimal.sqlite"
    save_project(path, {"id": "min", "name": "min", "points": [
        {"name": "A", "E": 0, "N": 0, "fixed": True}, {"name": "B", "E": 100, "N": 0, "fixed": True},
        {"name": "C", "E": 40, "N": 70}], "observations": [
        {"id": "d1", "kind": "distance", "from": "A", "to": "C", "value_m": 80.62},
        {"id": "d2", "kind": "distance", "from": "B", "to": "C", "value_m": 92.20}]})
    result = run_measured_adjustment(path)
    assert result["dof"] == 0 and result["global_test"]["passed"] is True
    assert result["global_test"]["statistic"] is None  # undefined -> null, never NaN
    json.dumps(result, allow_nan=False)
    assert "## 平差坐标" in measured_report_markdown(result)


def test_azimuth_across_north_wraps():
    from ctrlnet.measured import adjust_measured_payload
    pts = [{"id": "A", "e": 0.0, "n": 0.0, "role": "fixed"}, {"id": "B", "e": 0.01, "n": 1000.0, "role": "free"}]
    obs = [{"type": "azimuth", "id": "az", "from": "A", "to": "B", "sigma_arcsec": 1.0, "value_deg": 359.9995},
           {"type": "distance", "id": "d1", "from": "A", "to": "B", "a_m": 0.002, "b_ppm": 0.0, "value_m": 1000.0},
           {"type": "distance", "id": "d2", "from": "A", "to": "B", "a_m": 0.002, "b_ppm": 0.0, "value_m": 1000.001}]
    result = adjust_measured_payload({"points": pts, "observations": obs})
    b = {p["name"]: p for p in result["points"]}["B"]
    assert result["converged"] and b["E"] == pytest.approx(-1000.0005 * 0.0005 * 3.141592653589793 / 180, abs=1e-6)
    assert b["N"] == pytest.approx(1000.0005, abs=1e-6)


def test_project_removal_limit_and_cache_isolation(tmp_path):
    path = _simulated_project(tmp_path / 'limit.sqlite')
    automatic = run_measured_adjustment(path)
    inspect_only = run_measured_adjustment(path, max_remove=0)
    assert inspect_only['snooping']['removed'] == []
    assert inspect_only['snooping']['stopped_by_limit']
    assert inspect_only['n_active'] == inspect_only['n_observations']
    assert not inspect_only['global_test']['passed']
    assert any(o['status'] == 'flagged' for o in inspect_only['observations'])
    assert run_measured_adjustment(path, max_remove=1)['snooping']['removed'] == ['d3']
    assert run_measured_adjustment(path) == automatic
    assert run_measured_adjustment(path, max_remove=0) == inspect_only


@pytest.mark.parametrize('limit', [-1, 1.5, True, '0'])
def test_project_rejects_invalid_removal_limit(tmp_path, limit):
    with pytest.raises(MeasuredDataError, match='max_remove'):
        run_measured_adjustment(tmp_path / 'unused.sqlite', max_remove=limit)


def test_cli_inspect_without_removal(tmp_path, capsys):
    path = _simulated_project(tmp_path / 'limit.sqlite')
    args = ['adjust', '--project', str(path), '--measured', '--max-remove', '0']
    assert cli_main(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['snooping']['removed'] == [] and data['snooping']['stopped_by_limit']
    assert cli_main(args + ['--format', 'md']) == 0
    assert '达到剔除上限' in capsys.readouterr().out
    for flags in (['--max-remove', '0'], ['--measured', '--max-remove', '-1'],
                  ['--measured', '--max-remove', '1.5']):
        with pytest.raises(SystemExit) as exc:
            cli_main(['adjust', '--project', str(path)] + flags)
        assert exc.value.code == 2


@pytest.mark.parametrize('kind', ['leveling', 'gnss'])
def test_project_component_removal_limit(tmp_path, kind):
    from mixed_fixtures import gnss_files, leveling_files
    from ctrlnet.fieldio import create_project
    import csv
    import io
    points_text, obs_text = (leveling_files if kind == 'leveling' else gnss_files)()
    rows = list(csv.DictReader(io.StringIO(obs_text)))
    # Deliberate synthetic corruption, not a reference accuracy claim.
    key = 'value' if kind == 'leveling' else 'dx'
    rows[0][key] = str(float(rows[0][key]) + 1.0)
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    modified = tmp_path / 'corrupted.sqlite'
    create_project(modified, points_text, observations_text=text.getvalue(), crs='LOCAL')
    inspect_only = run_measured_adjustment(modified, max_remove=0)
    comp = inspect_only['components'][0]
    assert comp['snooping']['removed'] == []
    assert comp['snooping']['stopped_by_limit']
    assert comp['n_active'] == comp['n_observations']
    assert not comp['global_test']['passed']
    automatic = run_measured_adjustment(modified)
    assert automatic['components'][0]['snooping']['removed']
    assert run_measured_adjustment(modified, max_remove=0) == inspect_only


def test_cli_removal_limit_with_custom_reliability_cache(tmp_path, capsys):
    """Concurrent product options retain both policies and distinct cache entries."""
    path = _simulated_project(tmp_path / 'combined-options.sqlite')
    args = ['adjust', '--project', str(path), '--measured', '--max-remove', '0',
            '--reliability-alpha', '0.01', '--reliability-power', '0.90']
    assert cli_main(args) == 0
    combined = json.loads(capsys.readouterr().out)
    assert combined['snooping']['removed'] == []
    assert combined['snooping']['stopped_by_limit']
    assert combined['reliability']['alpha'] == 0.01
    assert combined['reliability']['power'] == 0.90
    default = run_measured_adjustment(path)
    assert default['snooping']['removed'] == ['d3']
    assert default['reliability']['alpha'] == 0.001
    assert run_measured_adjustment(path, max_remove=0, reliability_alpha=0.01,
                                   reliability_power=0.90) == combined
    assert run_measured_adjustment(path) == default


def test_api_removal_limit_and_exports(tmp_path):
    """A synthetic blunder remains flagged at zero; exports use the same solution."""
    from ctrlnet.webmap.app import create_app
    path = _simulated_project(tmp_path / 'api-limit.sqlite')
    with TestClient(create_app(path, thesis_db=tmp_path / 't.sqlite')) as client:
        retained = client.get('/api/adjust/measured', params={'max_remove': 0})
        assert retained.status_code == 200
        body = retained.json()
        assert body['snooping']['removed'] == []
        assert body['snooping']['stopped_by_limit']
        assert body['n_active'] == body['n_observations']
        assert any(o['status'] == 'flagged' for o in body['observations'])
        assert not body['global_test']['passed']
        for limit in (None, 1):
            params = {} if limit is None else {'max_remove': limit}
            assert client.get('/api/adjust/measured', params=params).json()['snooping']['removed'] == ['d3']
        again = client.get('/api/adjust/measured', params={'max_remove': 0}).json()
        assert again == body  # automatic run must not contaminate this cached result
        export = client.get('/api/adjust/measured', params={'max_remove': 0, 'format': 'obs-csv'})
        assert export.status_code == 200
        import csv
        import io
        rows = list(csv.DictReader(io.StringIO(export.text.lstrip('\ufeff'))))
        assert any(r.get('status') == 'flagged' for r in rows)
        assert not any(r.get('status') == 'removed' for r in rows)
        md = client.get('/api/adjust/measured', params={'max_remove': 0, 'format': 'md'})
        assert md.status_code == 200 and 'd3' in md.text
        for invalid in ('-1', '0.5', 'true', 'NaN'):
            assert client.get('/api/adjust/measured', params={'max_remove': invalid}).status_code == 422


def test_cli_global_alpha_is_independent_and_cached(tmp_path, capsys):
    path = _simulated_project(tmp_path / 'global.sqlite', blunder_m=0)
    args = ['adjust', '--project', str(path), '--measured']
    baseline = run_measured_adjustment(path)
    assert cli_main(args + ['--global-alpha', '0.1']) == 0
    custom = json.loads(capsys.readouterr().out)
    for key in ('global_test_initial', 'global_test'):
        assert baseline[key]['alpha'] == 0.05
        assert custom[key]['alpha'] == 0.1
        assert custom[key]['critical_value'] < baseline[key]['critical_value']
        assert custom[key]['statistic'] == baseline[key]['statistic']
    assert custom['snooping'] == baseline['snooping']
    assert run_measured_adjustment(path) == baseline
    assert run_measured_adjustment(path, global_alpha=0.1) == custom
    assert cli_main(args + ['--global-alpha', '0.1', '--format', 'md']) == 0
    assert 'α = 0.1' in capsys.readouterr().out


@pytest.mark.parametrize('alpha', ['0', '0.5', '0.9999999999999999', 'nan', 'inf', '1e-20'])
def test_cli_rejects_invalid_global_alpha(tmp_path, capsys, alpha):
    path = _simulated_project(tmp_path / 'global.sqlite')
    assert cli_main(['adjust', '--project', str(path), '--measured', '--global-alpha', alpha]) == 2
    assert 'global_alpha' in capsys.readouterr().err


def test_global_alpha_requires_measured(tmp_path, capsys):
    path = _simulated_project(tmp_path / 'global.sqlite')
    with pytest.raises(SystemExit) as exc:
        cli_main(['adjust', '--project', str(path), '--global-alpha', '0.1'])
    assert exc.value.code == 2
    assert '--global-alpha 需要 --measured' in capsys.readouterr().err
