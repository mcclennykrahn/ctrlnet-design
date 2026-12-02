"""Optional iterative whole-baseline snooping (joint_snooping = chi2 | f); default behaviour unchanged."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.measured import MeasuredDataError, run_measured_adjustment
from ctrlnet.measured_networks import MeasuredNetworkError, adjust_gnss3d_measured, component_markdown

from mixed_fixtures import build, build_hybrid

REF = Path(__file__).resolve().parents[1] / "data" / "reference"


def _gps(blunders=()):
    g = json.loads((REF / "ghilani_section_17_8_gps.json").read_text(encoding="utf-8"))
    b = copy.deepcopy(g["baselines"])
    for idx, (dx, dy, dz) in blunders:
        b[idx]["dX"] += dx
        b[idx]["dY"] += dy
        b[idx]["dZ"] += dz
    return g["points"], b


def test_default_is_unchanged_and_adds_no_keys():
    pts, base = _gps([(3, (0.2, -0.12, 0.15))])
    a = adjust_gnss3d_measured(pts, base)
    for off in (None, "none", "off", ""):
        b = adjust_gnss3d_measured(pts, base, joint_snooping=off)
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert "joint_snooping" not in a["snooping"] and a["snooping"]["test"] == "w"
    assert all("joint_test" not in r for r in a["snooping"]["history"])
    assert a["snooping"]["removed"] == ["BD"]


@pytest.mark.parametrize("mode", ["chi2", "f"])
def test_joint_modes_remove_the_blundered_baseline(mode):
    pts, base = _gps([(3, (0.2, -0.12, 0.15))])
    r = adjust_gnss3d_measured(pts, base, joint_snooping=mode)
    sn = r["snooping"]
    assert sn["removed"] == ["BD"] and sn["joint_snooping"] == mode and sn["test"] == "w"
    h1, h2 = sn["history"][0], sn["history"][-1]
    assert h1["joint_test"] == mode and h1["candidate"] == "BD" and h1["removed"] == "BD" and h1["component"] is None
    assert h1["p_value"] < 1e-10 and h1["max_abs_statistic"] > h1["critical_value"]
    assert h1["df"] == ([3] if mode == "chi2" else [3, 24])
    assert h2["removed"] is None and h2["p_value"] > 0.001  # the next round stops below the critical value
    bd = next(o for o in r["observations"] if o["id"] == "BD")
    assert bd["status"] == "removed"
    # without a blunder: no removal, no flagged baseline
    pts0, base0 = _gps()
    clean = adjust_gnss3d_measured(pts0, base0, joint_snooping=mode)
    assert clean["snooping"]["removed"] == [] and all(o["status"] == "ok" for o in clean["observations"])
    assert "整条基线" in "\n".join(component_markdown(r))


def test_largest_blunder_goes_first_by_p_value():
    pts, base = _gps([(3, (0.20, -0.12, 0.15)), (8, (0.06, 0.05, -0.07))])
    r = adjust_gnss3d_measured(pts, base, joint_snooping="chi2")
    hist = r["snooping"]["history"]
    assert hist[0]["candidate"] == "BD" and hist[0]["removed"] == "BD"
    ps = [h["p_value"] for h in hist if h["removed"]]
    assert ps[0] <= min(ps)


def test_bad_inputs():
    pts, base = _gps()
    with pytest.raises(MeasuredNetworkError, match="joint_snooping"):
        adjust_gnss3d_measured(pts, base, joint_snooping="w")


def test_project_level_option_cache_and_errors(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    plain = run_measured_adjustment(db)
    again = run_measured_adjustment(db, joint_snooping=None)
    assert again == plain  # same cache entry, unchanged
    chi = run_measured_adjustment(db, joint_snooping="chi2")
    comp = (chi.get("components") or [chi])[0]
    assert comp["snooping"]["joint_snooping"] == "chi2"
    assert "joint_snooping" not in (plain.get("components") or [plain])[0]["snooping"]
    assert run_measured_adjustment(db, joint_snooping="chi2") == chi  # cached under its own key
    with pytest.raises(MeasuredDataError, match="chi2 / f"):
        run_measured_adjustment(db, joint_snooping="t")
    lev = tmp_path / "l.sqlite"
    build("leveling", lev)
    with pytest.raises(MeasuredDataError, match="gnss3d"):
        run_measured_adjustment(lev, joint_snooping="f")
    hyb = tmp_path / "h.sqlite"
    build_hybrid(hyb)
    with pytest.raises(MeasuredDataError, match="separate"):
        run_measured_adjustment(hyb, model="hybrid", joint_snooping="f")


def test_api_and_cli(tmp_path, capsys):
    from ctrlnet.cli import adjust_main, network_main
    from ctrlnet.webmap.app import create_app

    db = tmp_path / "g.sqlite"
    build("gnss", db)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        base = client.get("/api/adjust/measured").json()
        j = client.get("/api/adjust/measured", params={"joint_snooping": "f"})
        assert j.status_code == 200
        comp = (j.json().get("components") or [j.json()])[0]
        assert comp["snooping"]["joint_snooping"] == "f"
        assert "joint_snooping" not in (base.get("components") or [base])[0]["snooping"]
        assert client.get("/api/adjust/measured", params={"joint_snooping": "x"}).status_code == 422
        assert client.get("/api/adjust/measured", params={"joint_snooping": "chi2", "model": "hybrid"}).status_code == 422
    out = tmp_path / "n.json"
    assert network_main([str(REF / "ghilani_section_17_8_gps.json"), "--joint-snooping", "chi2", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["snooping"]["joint_snooping"] == "chi2"
    assert network_main([str(REF / "ghilani_example_12_1.json"), "--joint-snooping", "f"]) == 2  # levelling network
    capsys.readouterr()
    assert adjust_main(["--project", str(db), "--measured", "--joint-snooping", "f", "--format", "md",
                        "--out", str(tmp_path / "m.md")]) in (0, None)
    assert "F（σ0 未知" in (tmp_path / "m.md").read_text(encoding="utf-8")
