"""GB 50026-2020 limit tables (manually read from the scan) and the optional product-mode path.

Default / thesis behaviour is unchanged: mountain still uses GB/T 12898 15√L / 3.75√n,
往返 stays at the plain coefficient, M_W only when N>20, and grade '5' is custom k=5.
"""

from __future__ import annotations

import json
import subprocess
import sys
from math import sqrt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_markdown, leveling_closures, leveling_k, normalize_closure_options
from ctrlnet.gb50026_limits import (
    GNSS_ASYNC_COMPONENT,
    GNSS_INDEP_RATIO,
    GNSS_MAX_RING_SIDES,
    GNSS_REPEAT_BASELINE,
    LEVELING_MOUNTAIN_L_K,
    LEVELING_MOUNTAIN_N_K,
    LEVELING_MW_LIMIT,
    LEVELING_PLAIN_K,
    STATIONS_PER_KM,
    TRAVERSE_2020,
    TRIG_HEIGHT_2020,
    compare_software_limits,
    normalize_leveling_standard,
    summary_counts,
)

ROOT = Path(__file__).resolve().parents[1]


def _loop(n_stations=16, last=-2.472, stations_on=True):
    pts = [{"name": n, "H": 100.0 if n == "A" else None, "fixed": n == "A"} for n in "ABCD"]
    dh = {"AB": 1.0, "BC": 2.0, "CD": -0.5, "DA": last}
    obs = [{"id": k, "from": k[0], "to": k[1], "dh": v, "length_km": 1.0,
            **({"n_stations": n_stations} if stations_on and n_stations else {})} for k, v in dh.items()]
    return pts, obs


def test_verified_table_values():
    t = {r["name"]: r for r in TRAVERSE_2020}
    assert t["三等"]["length_km"] == 14 and t["三等"]["mean_side_km"] == 3 and t["三等"]["angle_sigma_arcsec"] == 1.8
    assert t["三等"]["distance_sigma_mm"] == 20 and t["三等"]["distance_relative_denominator"] == 150000
    assert t["三等"]["sets_0_5"] == 4 and t["三等"]["sets_1"] == 6 and t["三等"]["sets_2"] == 10 and t["三等"]["sets_6"] is None
    assert t["三等"]["azimuth_closure_k"] == 3.6 and t["三等"]["relative_closure_denominator"] == 55000
    assert t["四等"]["length_km"] == 9 and t["四等"]["azimuth_closure_k"] == 5 and t["四等"]["relative_closure_denominator"] == 35000
    assert t["一级"]["azimuth_closure_k"] == 10 and t["二级"]["azimuth_closure_k"] == 16 and t["三级"]["azimuth_closure_k"] == 24
    assert t["一级"]["relative_closure_denominator"] == 15000 and t["三级"]["relative_closure_denominator"] == 5000
    assert LEVELING_PLAIN_K == {"2": 4.0, "3": 12.0, "4": 20.0, "5": 30.0}
    assert LEVELING_MW_LIMIT == {"2": 2.0, "3": 6.0, "4": 10.0, "5": 15.0}
    assert LEVELING_MOUNTAIN_N_K == {"3": 4.0, "4": 6.0}
    assert LEVELING_MOUNTAIN_L_K == {"3": 15.0, "4": 25.0}
    assert STATIONS_PER_KM == 16.0
    # 条文说明：15/√16 = 3.75，取整为 4；25/√16 = 6.25，取整为 6
    assert 15 / sqrt(16) == pytest.approx(3.75) and 25 / sqrt(16) == pytest.approx(6.25)
    trig = {r["name"]: r for r in TRIG_HEIGHT_2020}
    assert trig["四等"]["reciprocal_k"] == 40 and trig["四等"]["loop_k"] == 20
    assert trig["五等"]["reciprocal_k"] == 60 and trig["五等"]["loop_k"] == 30
    assert GNSS_ASYNC_COMPONENT == "2√n" and GNSS_REPEAT_BASELINE == "2√2"
    assert GNSS_INDEP_RATIO == 1.5 and GNSS_MAX_RING_SIDES == 6


def test_compare_software_limits_statuses():
    counts = summary_counts()
    assert counts == {"verified": 18, "inconsistent": 3, "rounded": 2, "not_in_software": 2, "total": 25}
    rows = compare_software_limits()
    by = {(r["topic"], r["grade"], r["field"]): r for r in rows}
    assert by[("M_W 适用条件", "—", "mw_applicable")]["status"] == "inconsistent"
    assert by[("水准山地往返较差", "三 / 四等", "repeat_limit")]["status"] == "inconsistent"
    assert by[("水准山地附合/环线", "三等", "limit")]["status"] == "rounded"
    assert by[("导线主要技术要求", "三等～三级", "table_3.3.1")]["status"] == "verified"
    assert by[("控制网边长测距作业", "三等～三级", "table_3.3.16")]["status"] == "verified"
    assert by[("电磁波测距三角高程", "四 / 五等", "table_4.3.2")]["status"] == "verified"
    assert by[("电磁波测距三角高程观测", "四 / 五等", "table_4.3.3")]["status"] == "verified"
    assert by[("水准每千米高差全中误差公式中的 N", "—", "mw_includes_routes")]["status"] == "inconsistent"
    assert by[("独立基线与必要基线比", "—", "indep_ratio")]["software"] == 1.5
    assert normalize_leveling_standard(None) == "gb12898"
    assert normalize_leveling_standard("2020") == "gb50026-2020"
    with pytest.raises(ValueError):
        normalize_leveling_standard("gb99999")


def test_default_fifth_is_custom_k_and_2020_uses_table():
    assert leveling_k("5")[0] == 5.0 and leveling_k("5")[2] is None
    assert leveling_k("5", allow_fifth=True) == (30.0, "五等 ±30√L mm", "5")
    pts, obs = _loop()
    custom = leveling_closures(pts, obs, grade="5")
    assert custom["grade"] is None and custom["k_mm_per_sqrt_km"] == 5.0
    fifth = leveling_closures(pts, obs, grade="5", leveling_standard="gb50026-2020")
    assert fifth["grade"] == "5" and fifth["k_mm_per_sqrt_km"] == 30.0
    assert fifth["loops"][0]["limit_mm"] == pytest.approx(30 * 2)


def test_2020_mountain_uses_rounded_n_and_same_column_for_repeats():
    pts, obs = _loop(last=-2.469)  # W = +31 mm, L = 4 km, n = 64
    default = leveling_closures(pts, obs, grade="3", terrain="mountain")
    lp = default["loops"][0]
    assert lp["w_mm"] == pytest.approx(31.0)
    assert lp["limit_mm"] == pytest.approx(3.75 * 8) and not lp["ok"]  # 30 mm
    opt = leveling_closures(pts, obs, grade="3", terrain="mountain", leveling_standard="gb50026-2020")
    lp2 = opt["loops"][0]
    assert lp2["limit_basis"] == "n" and lp2["limit_mm"] == pytest.approx(4 * 8) and lp2["ok"]  # 32 mm
    assert opt["mountain_n_k"] == 4.0 and opt["leveling_standard"] == "gb50026-2020"
    # 无测站数时退回 15√L（与默认山区 L 栏相同）
    no_n = leveling_closures(pts, _loop(stations_on=False, last=-2.469)[1], grade="3",
                             terrain="mountain", leveling_standard="gb50026-2020")["loops"][0]
    assert no_n["limit_basis"] == "L" and no_n["limit_mm"] == pytest.approx(15 * 2) and not no_n["ok"]
    g4 = leveling_closures(pts, obs, grade="4", terrain="mountain", leveling_standard="gb50026-2020")["loops"][0]
    assert g4["limit_mm"] == pytest.approx(6 * 8)  # 48 mm（默认未取整是 50）
    # 往返较差：默认仍 12√L；2020 与环线同栏，有站数时 4√n
    rep = obs + [{"id": "AB2", "from": "B", "to": "A", "dh": -1.014, "length_km": 1.0, "n_stations": 16}]
    drep = leveling_closures(pts, rep, grade="3", terrain="mountain")["repeats"][0]
    assert abs(drep["w_mm"]) == pytest.approx(14.0) and drep["limit_mm"] == pytest.approx(12.0) and not drep["ok"]
    r20 = leveling_closures(pts, rep, grade="3", terrain="mountain", leveling_standard="gb50026-2020")["repeats"][0]
    assert r20["limit_basis"] == "n" and r20["limit_mm"] == pytest.approx(4 * 4) and r20["ok"]  # 16 mm
    md = closures_markdown({"networks": [opt]})
    assert "GB 50026-2020 表 4.2.1" in md and "4√n" in md
    assert "GB/T 12898-2009 表 9" in closures_markdown({"networks": [default]})
    with pytest.raises(ClosureError):
        leveling_closures(pts, obs, leveling_standard="not-a-standard")


def test_2020_mw_without_twenty_rings():
    pts, obs = _loop()
    default = leveling_closures(pts, obs, grade="3")
    assert default["mw_loops"] == 1 and default["mw_applicable"] is False
    opt = leveling_closures(pts, obs, grade="3", leveling_standard="gb50026-2020")
    assert opt["mw_applicable"] is True and opt["mw_limit_mm"] == 6.0
    md = closures_markdown({"networks": [opt]})
    assert "仅供参考" not in md and "限值 6 mm" in md


def test_option_through_cli_api_and_report(tmp_path):
    sys.path.insert(0, str(ROOT / "tests"))
    from mixed_fixtures import build
    from ctrlnet.reportgen import build_report
    pts, obs = _loop(last=-2.469)
    net = tmp_path / "lev.json"
    net.write_text(json.dumps({"type": "leveling", "points": pts, "observations": obs}, ensure_ascii=False))
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}
    cmd = [sys.executable, "-m", "ctrlnet.cli", "closures", str(net), "--grade", "3", "--terrain", "mountain",
           "--leveling-standard", "gb50026-2020", "--format", "json"]
    out = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)["networks"][0]
    assert got["loops"][0]["limit_mm"] == pytest.approx(32.0) and got["loops"][0]["ok"]
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    md = build_report(db, out_dir=tmp_path / "o",
                      closure_options={"terrain": "mountain", "leveling_standard": "gb50026-2020"})["markdown"]
    assert "--leveling-standard gb50026-2020" in md
    assert "--leveling-standard" not in build_report(db, out_dir=tmp_path / "o2")["markdown"]
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        j = client.get("/api/closures?terrain=mountain&leveling_standard=gb50026-2020").json()["networks"][0]
        assert j["leveling_standard"] == "gb50026-2020"
        assert client.get("/api/closures?leveling_standard=bogus").status_code == 422
        r = client.get("/api/report?format=md&terrain=mountain&leveling_standard=gb50026-2020")
        assert r.status_code == 200 and "--leveling-standard gb50026-2020" in r.text
    opts = normalize_closure_options({"leveling_standard": "gb50026-2020", "grade": "5"})
    assert opts["leveling_standard"] == "gb50026-2020" and opts["grade"] == "5"
