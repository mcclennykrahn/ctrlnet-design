"""Combined planar + levelling + 3-D GNSS adjustment (ctrlnet.hybrid): book equivalences, a synthetic
coupled network (exact recovery, Monte Carlo statistics, blunders) and the store / web / CLI path."""
from __future__ import annotations

from math import pi
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.gnss import ecef_to_geodetic
from ctrlnet.hybrid import hybrid_report_markdown, HybridError, adjust_hybrid, hybrid_inputs_from_payload
from ctrlnet.measured import MeasuredDataError, measured_report_markdown, run_measured_adjustment
from ctrlnet.measured_networks import adjust_network_measured
from ctrlnet.store import get_or_compute_result, snapshot
from ctrlnet.tmcrs import tm_forward, tm_params

from mixed_fixtures import HYB_CRS, HYB_TRUTH, HYB_ZETA, _load, build, build_hybrid, hybrid_synthetic


def _gps_17_8_utm():
    g = _load("ghilani_section_17_8_gps.json")
    ex = g["expected"]["XYZ"]
    tm = tm_params("EPSG:32616")  # the book's network lies in UTM zone 16 (Wisconsin, ~89.9 W)
    pts = []
    for p in g["points"]:
        xyz = [p["X"], p["Y"], p["Z"]] if p.get("fixed") else [round(v) for v in ex[p["name"]]]
        lat, lon, h = ecef_to_geodetic(xyz)
        e, n = tm_forward(lat, lon, tm)
        pts.append({"name": p["name"], "E": e, "N": n, "h": h, "ecef": xyz, "fixed_3d": bool(p.get("fixed"))})
    obs = [{"id": b["id"], "kind": "gnss3d", "from": b["from"], "to": b["to"], "dX": b["dX"], "dY": b["dY"],
            "dZ": b["dZ"], "cov": b["cov"]} for b in g["baselines"]]
    return g, pts, obs


def test_gnss_17_8_on_utm_grid_equals_ecef_solution():
    g, pts, obs = _gps_17_8_utm()
    r = adjust_hybrid(pts, obs, crs="EPSG:32616")
    ref = adjust_network_measured(g)
    assert r["dof"] == ref["dof"] == 27 and r["converged"]
    assert round(r["sigma0_hat"] ** 2, 4) == g["expected"]["reference_variance"]  # 0.6135
    assert r["vtpv"] == pytest.approx(ref["vtpv"], rel=1e-6)
    refp = {p["name"]: p for p in ref["points"]}
    for p in r["points"]:
        if not p["fixed_3d"]:
            for k in "XYZ":
                assert p[k] == pytest.approx(refp[p["name"]][k], abs=1e-6)
            # grid sigmas ~ local ENU sigmas (scale ~0.9996, small convergence angle)
            assert p["sigma_h_mm"] == pytest.approx(refp[p["name"]]["sigma_ENU_mm"][2], abs=0.02)


@pytest.mark.parametrize("kind", ["leveling", "mixed"])
def test_uncoupled_projects_equal_separate_adjustment(tmp_path, kind):
    db = tmp_path / f"{kind}.sqlite"
    build(kind, db)
    pts, rows, crs = hybrid_inputs_from_payload(snapshot(db, "base")["payload"])
    r = adjust_hybrid(pts, rows, crs=crs)
    sep = run_measured_adjustment(db, "base")
    lev = {p["name"]: p["H"] for p in sep["components"][0]["points"]}
    assert max(abs(p["H"] - lev[p["name"]]) for p in r["points"]) < 1e-8
    if kind == "mixed":
        ref = {p["name"]: p for p in sep["points"]}
        assert r["snooping"]["removed"] == sep["snooping"]["removed"] == ["QTR"]
        assert r["dof"] == sep["dof"] + sep["components"][0]["dof"] == 15
        assert max(max(abs(p["E"] - ref[p["name"]]["E"]), abs(p["N"] - ref[p["name"]]["N"])) for p in r["points"]) < 1e-7
        planar_vtpv = sep["sigma0_hat"] ** 2 * sep["dof"]
        assert r["vtpv"] == pytest.approx(planar_vtpv + sep["components"][0]["vtpv"], rel=1e-7)
    else:
        assert r["dof"] == 3 and r["sigma0_hat"] == pytest.approx(sep["components"][0]["sigma0_hat"], rel=1e-9)


def test_synthetic_exact_observations_recover_truth_and_zeta_plane():
    pts, rows = hybrid_synthetic()
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    assert r["dof"] == 19 and r["vtpv"] < 1e-10 and r["converged"]
    for p in r["points"]:
        e, n, h = HYB_TRUTH[p["name"]]
        assert abs(p["E"] - e) < 1e-6 and abs(p["N"] - n) < 1e-6 and abs(p["H"] - h) < 1e-6
    assert [round(z["value"], 9) for z in r["zeta"]] == list(HYB_ZETA)


def test_synthetic_monte_carlo_statistics_match_the_model():
    s2, dH6, dE4 = [], [], []
    prior = None
    for seed in range(200):
        pts, rows = hybrid_synthetic(seed=seed)
        r = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane", max_remove=0)
        s2.append(r["sigma0_hat"] ** 2)
        P = {p["name"]: p for p in r["points"]}
        dH6.append(P["P6"]["H"] - HYB_TRUTH["P6"][2])
        dE4.append(P["P4"]["E"] - HYB_TRUTH["P4"][0])
        prior = P
    assert abs(np.mean(s2) - 1.0) < 4 * np.sqrt(2 / 19) / np.sqrt(200)
    assert 0.85 < np.std(dH6, ddof=1) * 1000 / prior["P6"]["sigma_H_mm_prior"] < 1.15
    assert 0.85 < np.std(dE4, ddof=1) * 1000 / prior["P4"]["sigma_E_mm_prior"] < 1.15


@pytest.mark.parametrize("blunder,component", [(("L34", 0.030), None), (("G45", 0.060), "Z"),
                                               (("A643", 15 * pi / 648000), None)])
def test_synthetic_blunders_are_removed(blunder, component):
    pts, rows = hybrid_synthetic(seed=7, blunder=blunder)
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    assert r["global_test_initial"]["passed"] is False and r["global_test"]["passed"]
    assert r["snooping"]["removed"] == [blunder[0]] and r["snooping"]["history"][0]["component"] == component
    assert r["snooping"]["history"][0]["tied_with"] == []


def test_series_levelling_runs_are_reported_as_inseparable():
    # P6's height comes only from L46 and L65 (in series): a blunder in either gives identical |w|
    pts, rows = hybrid_synthetic(seed=7, blunder=("L65", 0.030))
    r = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    h = r["snooping"]["history"][0]
    assert r["global_test"]["passed"] and len(r["snooping"]["removed"]) == 1
    assert {h["removed"], *h["tied_with"]} == {"L46", "L65"} and abs(h["statistic"] - 4.6454) < 1e-3
    assert "无法区分" in hybrid_report_markdown(r)


def test_coupling_improves_heights_over_levelling_alone():
    pts, rows = hybrid_synthetic(seed=7)
    full = {p["name"]: p for p in adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")["points"]}
    lev = {p["name"]: p for p in adjust_hybrid(pts, [r for r in rows if r["kind"] == "leveling"],
                                                crs=HYB_CRS)["points"]}
    for n in ("P4", "P5", "P6"):
        assert full[n]["sigma_H_mm_prior"] < lev[n]["sigma_H_mm_prior"]


def test_model_errors_are_explained():
    pts, rows = hybrid_synthetic()
    with pytest.raises(HybridError, match="横轴墨卡托"):
        adjust_hybrid(pts, rows, crs="LOCAL")
    with pytest.raises(HybridError, match="zeta_m"):
        adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="given")
    with pytest.raises(HybridError, match="秩亏"):  # planar part alone: orientation about P1 undefined
        adjust_hybrid(pts, [r for r in rows if r["kind"] in ("distance", "angle")], crs=HYB_CRS)
    with pytest.raises(HybridError, match="Baarda"):
        adjust_hybrid(pts, rows, crs=HYB_CRS, test="tau")


def test_store_web_and_cli(tmp_path, capsys):
    from ctrlnet.cli import adjust_main
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "hyb.sqlite"
    summary = build_hybrid(db, seed=7)
    assert summary["warnings"] == [] and summary["fixed_3d"] == 1 and summary["fixed_h"] == 2
    r = run_measured_adjustment(db, "base", model="hybrid", zeta="plane")
    pts, rows = hybrid_synthetic(seed=7)
    direct = {p["name"]: p for p in adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")["points"]}
    assert r["dof"] == 19 and max(abs(p["H"] - direct[p["name"]]["H"]) for p in r["points"]) < 1e-7
    design = get_or_compute_result(db, "base", options={"confidence": 0.95})
    assert "planar" in design["summary"]["component_errors"] and design["summary"]["max_sigma_H_mm"] > 0
    rob = run_measured_adjustment(db, "base", model="hybrid", zeta="plane", robust="igg3")
    assert rob["robust"]["method"] == "igg3" and rob["robust"]["converged"] and "iterations" in rob["robust"]
    with pytest.raises(MeasuredDataError, match="k0"):
        run_measured_adjustment(db, "base", model="hybrid", zeta="plane", robust="igg3", robust_params={"k0": 3.0, "k1": 2.0})
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        assert client.get("/api/project").status_code == 200
        body = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane"}).json()
        assert body["network_type"] == "hybrid" and [z["name"] for z in body["zeta"]][0] == "zeta0_m"
        for fmt in ("md", "csv", "obs-csv", "geojson", "dxf"):
            res = client.get("/api/adjust/measured", params={"scenario": "base", "model": "hybrid", "zeta": "plane",
                                                              "format": fmt})
            assert res.status_code == 200, fmt
        assert client.get("/api/adjust/measured", params={"scenario": "base"}).status_code == 422  # separate: no planar datum
        assert client.get("/api/report", params={"scenario": "base"}).status_code == 200
    out = tmp_path / "h.md"
    assert adjust_main(["--project", str(db), "--measured", "--model", "hybrid", "--zeta", "plane", "--format", "md",
                        "--out", str(out)]) in (0, None)
    text = out.read_text(encoding="utf-8")
    assert "联合平差报告" in text and "zeta0_m" in text


@pytest.mark.parametrize('model', ['separate', 'hybrid'])
def test_project_removal_limit_reaches_mixed_engines(tmp_path, model):
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    normal = run_measured_adjustment(db, 'base', model=model)
    limited = run_measured_adjustment(db, 'base', model=model, max_remove=0)
    assert normal['snooping']['removed'] == ['QTR']
    assert limited['snooping']['removed'] == []
    assert limited['snooping']['stopped_by_limit']
    assert limited['n_active'] == limited['n_observations']
    assert run_measured_adjustment(db, 'base', model=model) == normal
    if model == 'separate':
        assert all(not c['snooping']['removed'] for c in limited['components'])


def test_cli_hybrid_removal_limit_markdown(tmp_path, capsys):
    from ctrlnet.cli import main
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    assert main(['adjust', '--project', str(db), '--scenario', 'base', '--measured',
                 '--model', 'hybrid', '--max-remove', '0', '--format', 'md']) == 0
    assert '达到剔除上限' in capsys.readouterr().out


def test_project_global_alpha_reaches_hybrid_and_separate_networks(tmp_path):
    db = tmp_path / 'mixed.sqlite'
    build('mixed', db)
    for model in ('hybrid', 'separate'):
        default = run_measured_adjustment(db, model=model)
        custom = run_measured_adjustment(db, model=model, global_alpha=0.1)
        assert run_measured_adjustment(db, model=model) == default
        networks = [custom, *custom.get('components', [])]
        for network in networks:
            assert network['global_test_initial']['alpha'] == 0.1
            assert network['global_test']['alpha'] == 0.1
        assert 'α = 0.1' in measured_report_markdown(custom)


def test_hybrid_global_test_uses_upper_tail_without_subtraction():
    from scipy.stats import chi2

    from ctrlnet.hybrid import _global

    result = _global(73.2, 2, 1.6e-16, chi2)
    assert result['p_value'] < result['alpha']
    assert result['statistic'] > result['critical_value']
    assert result['passed'] is False
