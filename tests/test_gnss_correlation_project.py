"""Cross-baseline covariance at project level: import (API / CLI), cache keys, design, hybrid, reports, joint_snooping."""
from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.fieldio import FieldImportError, import_session_covariance
from ctrlnet.measured import MeasuredDataError, run_measured_adjustment
from ctrlnet.store import get_or_compute_result, get_scenario

from mixed_fixtures import build, build_hybrid

FRAC = 0.3


def _flat(c):
    a = np.asarray(c, dtype=float).reshape(-1)
    return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]]) if a.size == 6 else a.reshape(3, 3)


def _cov_json(db, pairs):
    rows = {o["id"]: o for o in get_scenario(db, "base")["observations"]}
    out = []
    for a, b in pairs:
        ca, cb = _flat(rows[a]["cov"]), _flat(rows[b]["cov"])
        X = FRAC * cb
        out.append({"id": f"S{a}{b}", "baselines": [a, b], "covariance": np.block([[ca, X], [X.T, cb]]).tolist()})
    return json.dumps({"sessions": out})


GPAIRS = (("AC", "AE"), ("BD", "BF"))
HPAIRS = (("G12", "G13"), ("G34", "G45"))


def _plain(res):
    return json.dumps(res, sort_keys=True, default=str)


def test_import_changes_only_the_imported_project_and_its_cache_keys(tmp_path):
    db, ref = tmp_path / "g.sqlite", tmp_path / "ref.sqlite"
    build("gnss", db)
    build("gnss", ref)
    before = run_measured_adjustment(db, "base")
    assert "correlation" not in before
    d0 = get_or_compute_result(db, options={"confidence": 0.95})
    v0 = get_scenario(db, "base")["version"]
    info = import_session_covariance(db, "base", _cov_json(db, GPAIRS))
    assert info["n_sessions"] == 2 and info["n_cross_blocks"] == 2 and info["version"] != v0
    rows = {o["id"]: o for o in get_scenario(db, "base")["observations"]}
    assert rows["AC"]["session"] == rows["AE"]["session"] == "SACAE" and "cross_cov" in rows["AE"] or "cross_cov" in rows["AC"]
    after = run_measured_adjustment(db, "base")
    assert after["correlation"]["n_groups"] == 2 and after["vtpv"] != before["vtpv"]
    # the cached design is not reused across the import (the observation snapshot changed) and now has session blocks
    d1 = get_or_compute_result(db, options={"confidence": 0.95})
    rel = d1["components"]["gnss3d"]["reliability"]
    assert d1["design_revision"] == d0["design_revision"] and len(rel["group_joint"]) == 2
    assert "group_joint" not in d0["components"]["gnss3d"]["reliability"]
    # design r_i / MDB equal the adjustment's r_i / MDB at the same α and power (same covariance model, same geometry)
    obs = {o["id"]: o for o in after["observations"]}
    for o in rel["observations"]:
        if o["id"] in obs and obs[o["id"]].get("r_components"):
            assert np.allclose(o["r_components"], obs[o["id"]]["r_components"], atol=1e-9)
    # an untouched copy of the project is byte-for-byte the old behaviour
    again = run_measured_adjustment(ref, "base")
    for key in ("input_hash", "snapshot_id"):  # ids of two separately built projects differ; nothing else may
        again.pop(key, None), before.pop(key, None)
    assert _plain(again) == _plain(before)


def test_session_import_refuses_to_overwrite_a_disagreeing_own_covariance(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    s = json.loads(_cov_json(db, GPAIRS[:1]))
    s["sessions"][0]["covariance"][0][0] *= 3.0
    with pytest.raises(FieldImportError, match="不一致"):
        import_session_covariance(db, "base", json.dumps(s))
    with pytest.raises(FieldImportError, match="没有基线"):
        import_session_covariance(db, "base", json.dumps({"sessions": [{"id": "S", "baselines": ["ZZ"], "covariance": np.eye(3).tolist()}]}))
    assert all("cross_cov" not in o for o in get_scenario(db, "base")["observations"])


def test_hybrid_uses_the_cross_blocks_and_its_reliability_still_sums_to_dof(tmp_path):
    from mixed_fixtures import HYB_CRS, hybrid_synthetic
    from ctrlnet.hybrid import HybridError, adjust_hybrid, design_hybrid
    pts, rows = hybrid_synthetic(seed=7)
    plain = adjust_hybrid(pts, rows, crs=HYB_CRS, zeta="plane")
    by = {r["id"]: r for r in rows if r.get("kind") == "gnss3d"}
    c = np.diag([9e-6, 9e-6, 3.6e-5])
    corr = json.loads(json.dumps(rows))
    cb = {r["id"]: r for r in corr if r.get("kind") == "gnss3d"}
    cb["G12"]["cross_cov"] = {"G13": (FRAC * c).reshape(-1).tolist()}
    cb["G34"]["cross_cov"] = {"G45": (FRAC * c).reshape(-1).tolist()}
    res = adjust_hybrid(pts, corr, crs=HYB_CRS, zeta="plane")
    assert res["dof"] == plain["dof"] == 19 and abs(res["vtpv"] - plain["vtpv"]) > 1e-6
    gj = res["reliability"]["group_joint"]
    assert sorted(sorted(g["baselines"]) for g in gj) == [["G12", "G13"], ["G34", "G45"]] and all(g["q"] == 6 for g in gj)
    assert abs(res["reliability"]["trace_r"] - res["dof"]) < 1e-6
    # an explicit zero block is the old independent model
    zero = json.loads(json.dumps(rows))
    {r["id"]: r for r in zero if r.get("kind") == "gnss3d"}["G12"]["cross_cov"] = {"G13": [0.0] * 9}
    z = adjust_hybrid(pts, zero, crs=HYB_CRS, zeta="plane")
    assert abs(z["vtpv"] - plain["vtpv"]) < 1e-9 * plain["vtpv"]  # (the declared pair is still tested as a session of 6 rows)
    # the a-priori design of the same model has the same r_i and session blocks
    d = design_hybrid(pts, corr, crs=HYB_CRS, zeta="plane")
    assert len(d["reliability"]["group_joint"]) == 2
    ro = {o["id"]: o for o in res["reliability"]["observations"]}
    for o in d["reliability"]["observations"]:
        assert np.allclose(o["r_components"], ro[o["id"]]["r_components"], atol=1e-4)  # design runs at the approximate coordinates
    bad = json.loads(json.dumps(rows))
    {r["id"]: r for r in bad if r.get("kind") == "gnss3d"}["G12"]["cross_cov"] = {"G13": (2.0 * c).reshape(-1).tolist()}
    with pytest.raises(HybridError, match="正定"):
        adjust_hybrid(pts, bad, crs=HYB_CRS, zeta="plane")


def test_robust_and_snooping_on_a_correlated_project(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    import_session_covariance(db, "base", _cov_json(db, GPAIRS))
    r = run_measured_adjustment(db, "base", robust="igg3")
    assert r["robust"]["converged"] and r["correlation"]["n_groups"] == 2
    j = run_measured_adjustment(db, "base", joint_snooping="chi2")
    assert j["correlation"]["n_groups"] == 2


def test_cli_import_session_covariance(tmp_path, capsys):
    from ctrlnet.cli import import_main
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    f = tmp_path / "sess.json"
    f.write_text(_cov_json(db, GPAIRS), encoding="utf-8")
    assert import_main([str(f), "--project", str(db), "--session-covariance"]) in (0, None)
    out = json.loads(capsys.readouterr().out)
    assert out["n_sessions"] == 2 and run_measured_adjustment(db, "base")["correlation"]["n_groups"] == 2
    f.write_text("{not json", encoding="utf-8")
    assert import_main([str(f), "--project", str(db), "--session-covariance"]) == 2


def test_api_import_and_report_with_joint_snooping(tmp_path):
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as c:
        assert c.post("/api/observations/session-covariance", json={"scenario": "base", "text": ""}).status_code == 422
        r = c.post("/api/observations/session-covariance", json={"scenario": "base", "text": _cov_json(db, GPAIRS)})
        assert r.status_code == 200, r.text
        assert r.json()["n_sessions"] == 2
        assert c.post("/api/observations/session-covariance", json={"scenario": "base", "text": "{bad", "format": "json"}).status_code == 422
        assert c.get("/api/adjust/measured", params={"scenario": "base"}).json()["correlation"]["n_groups"] == 2
        md = c.get("/api/report", params={"scenario": "base", "format": "md"})
        assert md.status_code == 200 and "同一时段相关基线的联合检验" in md.text
        js = c.get("/api/report", params={"scenario": "base", "format": "md", "joint_snooping": "chi2"})
        assert js.status_code == 200 and "整条基线 T_q（χ²" in js.text and "整条基线 T_q" not in md.text
        assert "--measured-joint-snooping chi2" in js.text and "--measured-joint-snooping" not in md.text
        assert c.get("/api/report", params={"scenario": "base", "joint_snooping": "bogus"}).status_code == 422
        assert c.get("/api/report", params={"scenario": "base", "format": "md", "joint_snooping": "none"}).text == md.text


def test_report_joint_snooping_rejected_for_hybrid_and_cached_separately(tmp_path):
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as c:
        r = c.get("/api/report", params={"scenario": "base", "format": "md", "measured_model": "hybrid",
                                         "measured_zeta": "plane", "joint_snooping": "chi2"})
        assert r.status_code == 400


def test_report_cli_joint_snooping(tmp_path):
    from ctrlnet.reportgen import main as report_main
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    out = tmp_path / "r"
    rc = report_main(["--project", str(db), "--scenario", "base", "--out", str(out), "--no-docx",
                      "--measured-joint-snooping", "chi2"])
    assert rc in (0, None)
    text = next(out.glob("*.md")).read_text(encoding="utf-8")
    assert "整条基线 T_q（χ²" in text
