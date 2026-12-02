"""往返 / 对向 / 重复观测（ctrlnet.repeats）：配对识别、较差统计、限差（不预设）、取均值与逐条两种方式、CLI / API / 报告。"""
from __future__ import annotations

import json
from math import hypot, sqrt

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.measured import run_measured_adjustment
from ctrlnet.reduction import slope_to_arc
from ctrlnet.repeats import (RepeatsError, apply, identify, load_context, normalize_settings, repeats_markdown, settings_from_cli,
                             settings_from_query, trig_fingerprint)
from ctrlnet.store import save_project
from ctrlnet.webmap.app import create_app

PTS = [{"name": "A", "E": 0, "N": 0, "fixed": True, "elevation_m": 100.0, "metadata": {"fixed_h": True}},
       {"name": "B", "E": 1000, "N": 0, "fixed": True, "elevation_m": 110.0, "metadata": {"fixed_h": True}},
       {"name": "C", "E": 500, "N": 800, "fixed": False, "elevation_m": 105.0, "metadata": {}}]


def _obs():
    return [
        {"id": "d1", "type": "distance", "from": "A", "to": "C", "value_m": 943.398, "a_m": 0.003, "b_ppm": 5},
        {"id": "d2", "type": "distance", "from": "C", "to": "A", "value_m": 943.402, "a_m": 0.003, "b_ppm": 5},
        {"id": "d3", "type": "distance", "from": "B", "to": "C", "value_m": 943.395, "a_m": 0.003, "b_ppm": 5},
        {"id": "l1", "type": "leveling", "from": "A", "to": "C", "value_m": 5.0021, "length_km": 1.0, "sigma_mm": 2.0},
        {"id": "l2", "type": "leveling", "from": "C", "to": "A", "value_m": -5.0030, "length_km": 1.0, "sigma_mm": 2.0},
        {"id": "l3", "type": "leveling", "from": "B", "to": "C", "value_m": -4.9988, "length_km": 1.0, "sigma_mm": 2.0},
    ]


def _payload():
    return {"name": "x", "points": [dict(p) for p in PTS], "observations": _obs()}


def _settings(**kw):
    return normalize_settings({"mode": "mean", **kw})


def _sig_m(row):
    d = row["value_m"]
    return sqrt(row["a_m"] ** 2 + (row["b_ppm"] * 1e-6 * d) ** 2)


# ---- 设置 ------------------------------------------------------------------------------------------
def test_normalize_none_and_defaults():
    assert normalize_settings(None) is None and normalize_settings({}) is None
    s = normalize_settings({"mode": "mean"})
    assert s["families"] == ["distance", "leveling"] and s["correlation"] == 0.0 and s["tolerance"] == {} and s["trig"] == {}
    assert normalize_settings(s) == s  # canonical form is a fixed point (it is what reports reproduce)


@pytest.mark.parametrize("raw,needle", [
    ({"mode": "median"}, "mode"),
    ({"mode": "mean", "foo": 1}, "不认识"),
    ({"mode": "mean", "correlation": 1.0}, "correlation"),
    ({"mode": "mean", "families": ["gnss"]}, "families"),
    ({"mode": "mean", "families": ["trig"]}, "sigma_zenith_arcsec"),
    ({"mode": "mean", "tolerance": {"leveling": {"grade": "9"}}}, "水准等级"),
    ({"mode": "mean", "tolerance": {"trig": {"grade": "二等"}}}, "三角高程等级"),
    ({"mode": "mean", "tolerance": {"distance": {"grade": "九等"}}}, "测距等级"),
    ({"mode": "mean", "tolerance": {"angle": {"grade": "4"}}}, "tolerance"),
    ({"mode": "mean", "tolerance": {"leveling": {}, "distance": {"foo": 1}}}, "tolerance.distance"),
])
def test_normalize_rejects(raw, needle):
    with pytest.raises(RepeatsError) as exc:
        normalize_settings(raw)
    assert needle in str(exc.value)


def test_settings_parsers(tmp_path):
    assert settings_from_cli(None, None) is None
    assert settings_from_cli("mean", None) == {"mode": "mean"}
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"correlation": 0.3, "mode": "individual"}), encoding="utf-8")
    assert settings_from_cli("mean", str(f)) == {"correlation": 0.3, "mode": "mean"}
    assert settings_from_cli(None, '{"correlation": 0.1}') == {"correlation": 0.1}
    with pytest.raises(RepeatsError):
        settings_from_cli(None, "{bad")
    assert settings_from_query(None) is None and settings_from_query("off") is None
    assert settings_from_query("mean") == {"mode": "mean"}
    assert settings_from_query('{"mode":"mean"}') == {"mode": "mean"}
    with pytest.raises(RepeatsError):
        settings_from_query("[1]")


# ---- 识别与较差统计 ---------------------------------------------------------------------------------
def test_pairing_and_unpaired():
    rep = identify(_payload(), {"mode": "individual"})
    fams = {(g["family"], tuple(g["pair"])): g for g in rep["groups"]}
    assert set(fams) == {("distance", ("A", "C")), ("leveling", ("A", "C"))}  # B–C observed once: not a repeat
    g = fams[("leveling", ("A", "C"))]
    assert g["rows"] == ["l1", "l2"] and g["forward_rows"] == ["l1"] and g["back_rows"] == ["l2"]
    assert g["stats"]["opposite_diff_mm"] == pytest.approx(-0.9, abs=1e-6)  # dh_fwd + dh_back
    assert rep["mode"] == "identify" and rep["n_rows_before"] == rep["n_rows_after"] == 6


def test_no_tolerance_no_flag():
    rep = identify(_payload(), {"mode": "individual"})
    assert rep["n_flagged"] == 0
    assert all(g["stats"]["flagged"] is None and g["stats"]["tolerance_enabled"] is False for g in rep["groups"])
    text = "\n".join(repeats_markdown(rep))
    assert "未设限差" in text and "**超限**" not in text


def test_leveling_tolerance_grade_and_manual():
    ok = identify(_payload(), {"mode": "individual", "tolerance": {"leveling": {"grade": "4"}}})
    g = next(g for g in ok["groups"] if g["family"] == "leveling")
    chk = g["stats"]["checks"]["opposite"]
    assert chk["limit_mm"] == pytest.approx(20.0) and chk["ok"] is True and ok["n_flagged"] == 0
    tight = identify(_payload(), {"mode": "individual", "tolerance": {"leveling": {"mm_per_sqrt_km": 0.5}}})
    g = next(g for g in tight["groups"] if g["family"] == "leveling")
    assert g["stats"]["flagged"] is True and tight["n_flagged"] == 1
    assert "**超限**" in "\n".join(repeats_markdown(tight))


def test_distance_tolerance_grade_and_manual():
    rep = identify(_payload(), {"mode": "individual", "tolerance": {"distance": {"grade": "三等", "instrument_mm": 10}}})
    g = next(g for g in rep["groups"] if g["family"] == "distance")
    rt = g["stats"]["checks"]["round_trip"]
    from ctrlnet.edm import ranging_check
    ref = ranging_check({"grade": "三等", "instrument_mm": 10, "forward_m": 943.398, "back_m": 943.402,
                       "a_mm": 3.0, "b_mm_per_km": 5.0})["checks"]["round_trip"]
    assert abs(rt["value_mm"]) == pytest.approx(4.0, abs=1e-6)
    assert rt["limit_mm"] == pytest.approx(ref["limit"], rel=1e-9)  # the GB 50026 table value, reused as is
    fixed = identify(_payload(), {"mode": "individual", "tolerance": {"distance": {"fixed_mm": 3.0}}})
    g = next(g for g in fixed["groups"] if g["family"] == "distance")
    assert g["stats"]["flagged"] is True  # 4 mm spread > 3 mm manual limit
    loose = identify(_payload(), {"mode": "individual", "tolerance": {"distance": {"fixed_mm": 5.0}}})
    assert loose["n_flagged"] == 0


def test_pair_filters():
    ex = identify(_payload(), {"mode": "individual", "exclude_pairs": [["C", "A"]]})
    assert ex["groups"] == []
    inc = identify(_payload(), {"mode": "individual", "include_pairs": [["A", "C"]], "families": ["leveling"]})
    assert [g["family"] for g in inc["groups"]] == ["leveling"]
    rows = identify(_payload(), {"mode": "individual", "exclude_rows": ["l2"]})
    assert all(g["family"] != "leveling" for g in rows["groups"])


def test_same_direction_repeats_are_grouped():
    p = _payload()
    p["observations"].append({"id": "l1b", "type": "leveling", "from": "A", "to": "C", "value_m": 5.0025, "length_km": 1.0, "sigma_mm": 2.0})
    g = next(g for g in identify(p, {"mode": "individual"})["groups"] if g["family"] == "leveling")
    assert g["rows"] == ["l1", "l2", "l1b"] and len(g["forward_rows"]) == 2


# ---- 随机模型 --------------------------------------------------------------------------------------
def test_individual_leaves_payload_identical():
    p = _payload()
    new, rep = apply(p, normalize_settings({"mode": "individual"}))
    assert new["observations"] == p["observations"] and new["points"] == p["points"]
    assert rep["mode"] == "individual" and rep["n_rows_after"] == 6


def test_mean_independent_halves_variance():
    new, rep = apply(_payload(), _settings())
    rows = {r["id"]: r for r in new["observations"]}
    lv = rows["l1~mean2"]
    assert lv["value_m"] == pytest.approx((5.0021 + 5.0030) / 2, abs=1e-12)  # opposite direction sign-aligned
    assert lv["sigma_mm"] == pytest.approx(2.0 / sqrt(2.0), rel=1e-12)  # Var(mean) = σ²/2
    d = rows["d1~mean2"]
    assert d["value_m"] == pytest.approx(943.400, abs=1e-9)
    assert _sig_m(d) == pytest.approx(_sig_m({"value_m": d["value_m"], "a_m": 0.003, "b_ppm": 5}) / sqrt(2.0), rel=1e-9)
    assert rep["n_rows_before"] == 6 and rep["n_rows_after"] == 4
    assert {r["id"] for r in new["observations"]} == {"d1~mean2", "l1~mean2", "d3", "l3"}
    assert lv["repeat_of"] == ["l1", "l2"]


@pytest.mark.parametrize("rho", [0.2, 0.5, 0.9])
def test_mean_correlated_variance(rho):
    new, _ = apply(_payload(), _settings(correlation=rho))
    lv = next(r for r in new["observations"] if r["id"] == "l1~mean2")
    assert lv["sigma_mm"] == pytest.approx(2.0 * sqrt((1 + rho) / 2), rel=1e-12)  # [2σ² + 2ρσ²]/4
    d = next(r for r in new["observations"] if r["id"] == "d1~mean2")
    s0 = _sig_m({"value_m": d["value_m"], "a_m": 0.003, "b_ppm": 5})
    assert _sig_m(d) == pytest.approx(s0 * sqrt((1 + rho) / 2), rel=1e-9)


def test_mean_scale_correlation_only_scale_term():
    new, _ = apply(_payload(), _settings(correlation="scale"))
    d = next(r for r in new["observations"] if r["id"] == "d1~mean2")
    D = d["value_m"]
    a2 = 0.003 ** 2
    s2 = (5e-6 * D) ** 2
    expect = sqrt((2 * (a2 + s2) + 2 * s2) / 4.0)  # fixed term independent, scale term fully correlated
    assert _sig_m(d) == pytest.approx(expect, rel=1e-9)
    lv = next(r for r in new["observations"] if r["id"] == "l1~mean2")
    assert lv["sigma_mm"] == pytest.approx(2.0 / sqrt(2.0), rel=1e-12)  # "scale" is a distance-only notion


def test_mean_more_than_two_and_same_direction():
    p = _payload()
    p["observations"].append({"id": "l1b", "type": "leveling", "from": "A", "to": "C", "value_m": 5.0027, "length_km": 1.0, "sigma_mm": 2.0})
    new, _ = apply(p, _settings())
    lv = next(r for r in new["observations"] if r["id"].startswith("l1~mean"))
    assert lv["id"] == "l1~mean3"
    assert lv["value_m"] == pytest.approx((5.0021 + 5.0030 + 5.0027) / 3, abs=1e-12)
    assert lv["sigma_mm"] == pytest.approx(2.0 / sqrt(3.0), rel=1e-12)


def test_apply_does_not_mutate_input():
    p = _payload()
    snap = json.dumps(p, sort_keys=True)
    apply(p, _settings())
    assert json.dumps(p, sort_keys=True) == snap


# ---- 对向三角高程 ----------------------------------------------------------------------------------
HI, HT, K = 1.50, 1.60, 0.13
R = 6371000.0


def _zenith(S, dh, h_from):
    f = lambda z: slope_to_arc(S, radius_m=R, h_inst_m=h_from + HI, zenith_deg=z, refraction_k=K)["dh_m"] - HT + HI - dh
    lo, hi = 40.0, 140.0
    flo = f(lo)
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _trig_context(dz_arcsec=0.0, pairs=(("A", "B"),)):
    """Reciprocal trig observations (true k = refraction_k, no noise) for the given point pairs; ``dz_arcsec`` is a common zenith bias."""
    pts = {p["name"]: p for p in PTS}
    rows = []
    for j, (a, b) in enumerate(pairs):
        D = hypot(pts[b]["E"] - pts[a]["E"], pts[b]["N"] - pts[a]["N"])
        dh = pts[b]["elevation_m"] - pts[a]["elevation_m"]
        for k, (f, t, sign) in enumerate([(a, b, 1.0), (b, a, -1.0)]):
            S = hypot(D, dh)
            z = _zenith(S, sign * dh, pts[f]["elevation_m"]) + dz_arcsec / 3600.0
            rows.append({"id": f"t{j}_{k}", "type": "distance", "from": f, "to": t, "value_m": D, "a_m": 0.003, "b_ppm": 2.0,
                         "zenith_deg": z, "hi_m": HI, "ht_m": HT, "metadata": {"reduction": {"raw_value_m": S}}})
    return rows, pts


TRIG = {"sigma_zenith_arcsec": 1.0, "sigma_instrument_mm": 1.0, "sigma_target_mm": 1.0, "sigma_k": 0.10, "refraction_k": K}


def test_trig_reciprocal_mean_recovers_true_dh_and_k_cancels():
    rows, pts = _trig_context()
    payload = {"name": "t", "points": [dict(p) for p in PTS], "observations": [dict(r) for r in rows]}
    ctx = (rows, pts)
    new, rep = apply(payload, normalize_settings({"mode": "mean", "families": ["trig"], "trig": TRIG}), context=ctx)
    dh_rows = [r for r in new["observations"] if r["type"] == "leveling"]
    assert len(dh_rows) == 1 and dh_rows[0]["repeat_of"] == ["t0_0", "t0_1"]
    sign = 1.0 if (dh_rows[0]["from"], dh_rows[0]["to"]) == ("A", "B") else -1.0
    assert sign * dh_rows[0]["value_m"] == pytest.approx(10.0, abs=1e-6)

    def sig(k_corr, sigma_k):
        t = dict(TRIG, k_correlation=k_corr, sigma_k=sigma_k)
        n, _ = apply(payload, normalize_settings({"mode": "mean", "families": ["trig"], "trig": t}), context=ctx)
        return next(r for r in n["observations"] if r["type"] == "leveling")["sigma_mm"]

    indep, common, no_k = sig(0.0, 0.10), sig(1.0, 0.10), sig(0.0, 0.0)
    assert common == pytest.approx(no_k, rel=1e-9)  # forward and back refraction terms have opposite sign: γ=1 cancels them
    assert indep > no_k  # independent refraction errors do not cancel


def test_trig_individual_adds_one_height_row_per_leg():
    rows, pts = _trig_context()
    payload = {"name": "t", "points": [dict(p) for p in PTS], "observations": [dict(r) for r in rows]}
    new, rep = apply(payload, normalize_settings({"mode": "individual", "families": ["trig"], "trig": TRIG}), context=(rows, pts))
    dh = [r for r in new["observations"] if r["type"] == "leveling"]
    assert len(dh) == 2 and {r["id"] for r in dh} == {"t0_0~dh", "t0_1~dh"}
    for r in dh:
        s = 1.0 if (r["from"], r["to"]) == ("A", "B") else -1.0
        assert s * r["value_m"] == pytest.approx(10.0, abs=1e-6)
    assert rep["mode"] == "individual"


def test_trig_tolerance_grade_flags_large_reciprocal_difference():
    rows, pts = _trig_context(dz_arcsec=60.0)  # a common +60″ zenith bias shows up doubled in the reciprocal sum (~0.58 m)
    payload = {"name": "t", "points": [dict(p) for p in PTS], "observations": [dict(r) for r in rows]}
    rep = identify(payload, {"families": ["trig"], "trig": TRIG, "tolerance": {"trig": {"grade": "四等"}}}, context=(rows, pts))
    assert rep["n_flagged"] == 1
    clean_rows, _ = _trig_context()
    rep0 = identify({"name": "t", "points": [dict(p) for p in PTS], "observations": clean_rows},
                    {"families": ["trig"], "trig": TRIG, "tolerance": {"trig": {"grade": "四等"}}}, context=(clean_rows, pts))
    assert rep0["n_flagged"] == 0


def test_trig_fingerprint_changes_with_zenith():
    a = trig_fingerprint(_trig_context())
    b = trig_fingerprint(_trig_context(dz_arcsec=5.0))
    assert a != b and a == trig_fingerprint(_trig_context())


# ---- 平差集成 --------------------------------------------------------------------------------------
@pytest.fixture()
def proj(tmp_path):
    path = tmp_path / "p.sqlite"
    save_project(path, _payload())
    return path


def test_no_repeats_is_identical_and_cache_keys_unchanged(proj):
    base = run_measured_adjustment(proj, None, force=True)
    again = run_measured_adjustment(proj, None, repeats=None)
    assert "repeats" not in base and again["n_observations"] == base["n_observations"]
    assert json.dumps(base["points"], sort_keys=True) == json.dumps(again["points"], sort_keys=True)


def test_individual_mode_equals_plain_adjustment(proj):
    base = run_measured_adjustment(proj, None, force=True)
    ind = run_measured_adjustment(proj, None, repeats={"mode": "individual"}, force=True)
    assert ind["repeats"]["mode"] == "individual"
    assert json.dumps(ind["points"], sort_keys=True) == json.dumps(base["points"], sort_keys=True)
    assert ind["n_observations"] == base["n_observations"]


def test_mean_mode_reduces_rows_and_is_cached_separately(proj):
    base = run_measured_adjustment(proj, None, force=True)
    mean = run_measured_adjustment(proj, None, repeats={"mode": "mean"}, force=True)
    assert mean["n_observations"] < base["n_observations"] and mean["repeats"]["n_rows_after"] == 4
    again = run_measured_adjustment(proj, None, repeats={"mode": "mean"})
    assert again["repeats"] == mean["repeats"]
    other = run_measured_adjustment(proj, None, repeats={"mode": "mean", "correlation": 0.5})
    assert other["repeats"]["settings"]["correlation"] == 0.5
    plain = run_measured_adjustment(proj, None)
    assert "repeats" not in plain


def test_trig_via_project_uses_stored_zenith_and_heights(tmp_path):
    rows, pts = _trig_context(pairs=(("A", "C"), ("B", "C")))
    path = tmp_path / "t.sqlite"
    save_project(path, {"name": "t", "points": [dict(p) for p in PTS], "observations": rows})
    res = run_measured_adjustment(path, None, repeats={"mode": "mean", "families": ["trig"], "trig": TRIG}, force=True)
    comp = next(c for c in res["components"] if c.get("network_type") == "leveling")
    assert res["repeats"]["n_groups"] == 2 and comp["n_observations"] == 2
    hc = next(p["H"] for p in comp["points"] if p["name"] == "C")
    assert hc == pytest.approx(105.0, abs=1e-5)  # noise-free reciprocal data return the true height
    # a different zenith angle gives a different height
    rows2 = [dict(r) for r in rows]
    rows2[0]["zenith_deg"] += 0.002
    path2 = tmp_path / "t2.sqlite"
    save_project(path2, {"name": "t", "points": [dict(p) for p in PTS], "observations": rows2})
    res2 = run_measured_adjustment(path2, None, repeats={"mode": "mean", "families": ["trig"], "trig": TRIG})
    h1 = {p["name"]: p["H"] for p in next(c for c in res["components"] if c.get("network_type") == "leveling")["points"]}
    h2 = {p["name"]: p["H"] for p in next(c for c in res2["components"] if c.get("network_type") == "leveling")["points"]}
    assert h1 != h2


def test_load_context_default_scenario(proj):
    rows, pts = load_context(proj, None)
    assert len(rows) == 6 and set(pts) == {"A", "B", "C"}


def test_height_fixed_only_by_metadata(tmp_path):
    """A planar-fixed point with an elevation is NOT height-fixed unless metadata.fixed_h says so."""
    rows, pts = _trig_context()
    pp = [dict(p) for p in PTS]
    pp[1]["metadata"] = {}  # B planar-fixed, height free
    rows, pts = _trig_context(pairs=(("A", "B"),))
    payload = {"name": "t", "points": pp, "observations": [dict(r) for r in rows]}
    new, _ = apply(payload, normalize_settings({"mode": "mean", "families": ["trig"], "trig": TRIG}),
                   context=(rows, {p["name"]: p for p in pp}))
    heights = {h["id"]: h for h in new.get("heights", [])}
    assert heights["A"].get("fixed") and not heights["B"].get("fixed")


# ---- CLI / API / 报告 ------------------------------------------------------------------------------
def test_cli_repeats_command_and_adjust(proj, capsys):
    from ctrlnet.cli import main
    assert main(["repeats", str(proj), "--leveling-grade", "4", "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["n_groups"] == 2 and out["n_flagged"] == 0
    assert main(["repeats", str(proj), "--config", '{"tolerance":{"leveling":{"mm_per_sqrt_km":0.1}}}', "--strict", "--format", "json"]) == 1
    capsys.readouterr()
    assert main(["repeats", str(proj), "--leveling-grade", "7"]) == 2
    capsys.readouterr()
    assert main(["adjust", "--project", str(proj), "--measured", "--repeats", "mean", "--format", "md", "--force"]) == 0
    md = capsys.readouterr().out
    assert "往返 / 对向 / 重复观测" in md and "取均值入平差" in md


def test_cli_repeats_requires_measured(proj):
    from ctrlnet.cli import main
    with pytest.raises(SystemExit):
        main(["adjust", "--project", str(proj), "--repeats", "mean"])


def test_api_repeats_endpoints_and_report(tmp_path):
    db = tmp_path / "p.sqlite"
    save_project(db, _payload())
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        rep = client.get("/api/repeats").json()
        assert rep["n_groups"] == 2 and rep["n_flagged"] == 0
        flagged = client.get("/api/repeats", params={"repeats": json.dumps({"tolerance": {"leveling": {"mm_per_sqrt_km": 0.1}}})}).json()
        assert flagged["n_flagged"] == 1
        assert client.get("/api/repeats", params={"repeats": '{"mode":"x"}'}).status_code == 422
        plain = client.get("/api/adjust/measured").json()
        assert "repeats" not in plain
        mean = client.get("/api/adjust/measured", params={"repeats": "mean"}).json()
        assert mean["repeats"]["mode"] == "mean" and mean["n_observations"] < plain["n_observations"]
        assert client.get("/api/adjust/measured", params={"repeats": "{bad"}).status_code == 422
        md = client.get("/api/adjust/measured", params={"repeats": "mean", "format": "md"}).text
        assert "往返 / 对向 / 重复观测" in md
        r1 = client.get("/api/report", params={"format": "md", "repeats": "mean"})
        assert r1.status_code == 200 and "往返 / 对向 / 重复观测" in r1.text and "--measured-repeats mean" in r1.text
        r0 = client.get("/api/report", params={"format": "md"})
        assert "往返 / 对向 / 重复观测" not in r0.text and "--measured-repeats" not in r0.text
        assert client.get("/api/report", params={"format": "md", "repeats": '{"mode":"zzz"}'}).status_code in (400, 422)
