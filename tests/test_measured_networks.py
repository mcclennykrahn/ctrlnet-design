"""Measured-mode levelling and 3-D GNSS baseline adjustment, validated against Ghilani & Wolf (2006).

Reference files: data/reference/ghilani_example_12_1.json (Example 12.1) and
data/reference/ghilani_section_17_8_gps.json (Section 17.8).  Book residuals are adjusted -
observed; ctrlnet's are observed - adjusted, hence the negation below.
"""
import copy
import json
from pathlib import Path

import pytest

from ctrlnet.cli import main as cli_main
from ctrlnet.measured_networks import (
    MeasuredNetworkError,
    adjust_gnss3d_measured,
    adjust_leveling_measured,
    adjust_network_measured,
    load_network_input,
    network_report_markdown,
)

REF = Path(__file__).resolve().parents[1] / "data" / "reference"


def _load(name):
    return json.loads((REF / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def lev():
    return _load("ghilani_example_12_1.json")


@pytest.fixture(scope="module")
def gps():
    return _load("ghilani_section_17_8_gps.json")


# --- Example 12.1 levelling --------------------------------------------------------------

def test_leveling_example_12_1_heights_and_residuals(lev):
    r = adjust_network_measured(lev)
    exp = lev["expected"]
    heights = {p["name"]: p["H"] for p in r["points"]}
    for name, H in exp["H"].items():
        assert heights[name] == pytest.approx(H, abs=5e-5)  # book prints 0.1 mm
    for o in r["observations"]:
        assert o["status"] == "ok"
        assert o["residual_mm"] / 1000.0 == pytest.approx(-exp["residuals_book_m"][o["id"]], abs=5e-5)
    assert r["dof"] == exp["dof"] == 3
    assert r["n_unknowns"] == 3


def test_leveling_example_12_1_statistics_and_book_inconsistency(lev):
    r = adjust_network_measured(lev)
    exp = lev["expected"]
    # full-precision V'PV vs the book's 1.26976 (book's own rounded residuals give 1.27232)
    assert r["vtpv"] == pytest.approx(1.27212, abs=5e-5)
    assert abs(r["vtpv"] - exp["vtwv"]) / exp["vtwv"] < 0.003
    assert r["sigma0_hat"] == pytest.approx(0.6512, abs=1e-4)
    # printed S0 0.6575 does not equal sqrt(1.26976/3) = 0.6506; ours lies between, within 0.01
    assert (exp["vtwv"] / 3) ** 0.5 == pytest.approx(0.6506, abs=1e-4)
    assert abs(r["sigma0_hat"] - exp["S0"]) < 0.01
    assert r["global_test"]["passed"] and r["snooping"]["removed"] == []


def test_leveling_matches_existing_solver(lev):
    from ctrlnet.leveling import HeightDifference, LevelingNetwork, LevelingPoint, solve_leveling

    pts = [LevelingPoint("A", 437.596, True)] + [LevelingPoint(n, 440.0) for n in "BCD"]
    obs = [HeightDifference(o["from"], o["to"], o["dh"], sigma_mm=o["sigma_mm"], label=o["id"])
           for o in lev["observations"]]
    ref = solve_leveling(LevelingNetwork(pts, obs))
    r = adjust_network_measured(lev)
    for p in r["points"]:
        assert p["H"] == pytest.approx(ref.height(p["name"]), abs=1e-9)


def test_leveling_blunder_w_detects_tau_cannot_at_r3(lev):
    data = copy.deepcopy(lev)
    next(o for o in data["observations"] if o["id"] == "CD")["dh"] += 0.030
    w = adjust_network_measured(data, test="w")
    assert w["global_test_initial"]["passed"] is False
    assert w["snooping"]["removed"] == ["CD"]
    assert next(o for o in w["observations"] if o["id"] == "CD")["status"] == "removed"
    tau = adjust_network_measured(data, test="tau")
    # |tau| <= sqrt(r) = 1.73 for r = 3: tau snooping is powerless in this network
    assert tau["snooping"]["removed"] == []
    assert max(abs(o["initial_statistic"]) for o in tau["observations"]) <= 3 ** 0.5 + 1e-9


def test_leveling_sigma_from_length(lev):
    data = copy.deepcopy(lev)
    for o in data["observations"]:
        o.pop("sigma_mm")
        o["length_km"] = 4.0
        o["sigma_per_km_mm"] = 2.0
    r = adjust_network_measured(data)
    assert all(o["sigma_mm"] == pytest.approx(4.0) for o in r["observations"])


# --- Section 17.8 GNSS ----------------------------------------------------------------------

def test_gnss_section_17_8_reproduces_book(gps):
    r = adjust_network_measured(gps)
    exp = gps["expected"]
    assert r["dof"] == exp["dof"] == 27
    assert round(r["sigma0_hat"] ** 2, 4) == exp["reference_variance"]  # 0.6135
    assert round(r["sigma0_hat"], 2) == exp["So"]
    for p in r["points"]:
        if p["fixed"]:
            continue
        for i, k in enumerate("XYZ"):
            assert p[k] == pytest.approx(exp["XYZ"][p["name"]][i], abs=1e-5)
        assert [round(s / 1000.0, 4) for s in p["sigma_XYZ_mm"]] == exp["sigma_XYZ"][p["name"]]
    for o in r["observations"]:
        for c in range(3):
            assert o["residual_mm"][c] / 1000.0 == pytest.approx(-exp["residuals_book_m"][o["id"]][c], abs=6e-6)
    assert r["global_test"]["passed"] and r["snooping"]["removed"] == []


def test_gnss_table_17_1_fa_dz_is_a_misprint(gps):
    data = copy.deepcopy(gps)
    next(b for b in data["baselines"] if b["id"] == "FA")["dZ"] = -4355.9062  # Table 17.1 value
    r = adjust_network_measured(data)
    assert round(r["sigma0_hat"] ** 2, 4) == 0.5005  # != published 0.6135


@pytest.mark.parametrize("test", ["w", "tau"])
def test_gnss_blunder_removed(gps, test):
    data = copy.deepcopy(gps)
    next(b for b in data["baselines"] if b["id"] == "DE")["dZ"] += 0.080
    r = adjust_network_measured(data, test=test)
    assert r["global_test_initial"]["passed"] is False
    assert r["snooping"]["removed"] == ["DE"]
    assert r["snooping"]["history"][0]["component"] == "Z"
    assert r["dof"] == 24 and r["global_test"]["passed"]
    de = next(o for o in r["observations"] if o["id"] == "DE")
    assert de["status"] == "removed" and "residual_mm" not in de


def test_gnss_enu_sigma_and_geodetic(gps):
    r = adjust_network_measured(gps)
    c = next(p for p in r["points"] if p["name"] == "C")
    assert len(c["sigma_ENU_mm"]) == 3 and all(s > 0 for s in c["sigma_ENU_mm"])
    # rotation preserves the trace of the covariance
    assert sum(s * s for s in c["sigma_ENU_mm"]) == pytest.approx(sum(s * s for s in c["sigma_XYZ_mm"]), rel=1e-9)
    assert -90 < c["lat_deg"] < 90


def test_gnss_input_errors(gps):
    pts = copy.deepcopy(gps["points"])
    for p in pts:
        p["fixed"] = False
    with pytest.raises(MeasuredNetworkError, match="fixed"):
        adjust_gnss3d_measured(pts, gps["baselines"])
    bad = copy.deepcopy(gps["baselines"])
    bad[0]["cov"] = [1, 0, 0, -1, 0, 1]
    with pytest.raises(MeasuredNetworkError, match="正定"):
        adjust_gnss3d_measured(gps["points"], bad)
    lonely = gps["points"] + [{"name": "Z"}]
    with pytest.raises(MeasuredNetworkError, match="Z"):
        adjust_gnss3d_measured(lonely, gps["baselines"])
    with pytest.raises(MeasuredNetworkError, match="未知网类型"):
        adjust_network_measured({"type": "trig"})


def test_leveling_input_errors(lev):
    with pytest.raises(MeasuredNetworkError, match="dh"):
        adjust_leveling_measured(lev["points"], [{"id": "x", "from": "A", "to": "B", "sigma_mm": 1}])


# --- CLI / CSV / report --------------------------------------------------------------------

def test_cli_json_md_and_csv(tmp_path, gps, lev, capsys):
    out = tmp_path / "gps.json"
    assert cli_main(["network", str(REF / "ghilani_section_17_8_gps.json"), "--out", str(out)]) == 0
    assert round(json.loads(out.read_text())["sigma0_hat"] ** 2, 4) == 0.6135
    assert cli_main(["network", str(REF / "ghilani_example_12_1.json"), "--format", "md"]) == 0
    md = capsys.readouterr().out
    assert "水准网实测平差报告" in md and "448.1087" in md

    pts = tmp_path / "pts.csv"
    pts.write_text("name,X,Y,Z,fixed\n" + "\n".join(
        f"{p['name']},{p.get('X', '')},{p.get('Y', '')},{p.get('Z', '')},{'1' if p.get('fixed') else ''}"
        for p in gps["points"]) + "\n")
    bl = tmp_path / "bl.csv"
    bl.write_text("id,from,to,dX,dY,dZ,sxx,sxy,sxz,syy,syz,szz\n" + "\n".join(
        ",".join([b["id"], b["from"], b["to"], repr(b["dX"]), repr(b["dY"]), repr(b["dZ"])] + [repr(c) for c in b["cov"]])
        for b in gps["baselines"]) + "\n")
    data = load_network_input(pts, bl, "gnss3d")
    r = adjust_network_measured(data)
    assert round(r["sigma0_hat"] ** 2, 4) == 0.6135
    assert cli_main(["network", str(pts)]) == 2  # CSV needs observations + --type
    assert "GNSS 三维基线网实测平差报告" in network_report_markdown(r)


def test_spur_untestable_and_duplicate_ids(gps, lev):
    d = copy.deepcopy(gps)
    d["points"].append({"name": "S"})
    d["baselines"].append({"id": "FS", "from": "F", "to": "S", "dX": 1.0, "dY": 2.0, "dZ": 3.0,
                           "cov": [1e-4, 0, 0, 1e-4, 0, 1e-4]})
    r = adjust_network_measured(d)
    fs = next(o for o in r["observations"] if o["id"] == "FS")
    assert fs["statistic"] == [None, None, None] and fs["status"] == "ok"
    assert max(fs["redundancy"]) < 1e-6
    assert round(r["sigma0_hat"] ** 2, 4) == 0.6135  # spur adds no redundancy
    d = copy.deepcopy(gps)
    d["baselines"][1]["id"] = "AC"
    with pytest.raises(MeasuredNetworkError, match="重复"):
        adjust_network_measured(d)
    d = copy.deepcopy(lev)
    d["observations"][1]["id"] = "AB"
    with pytest.raises(MeasuredNetworkError, match="重复"):
        adjust_network_measured(d)
