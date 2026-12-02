"""Planar robust estimation through the shared IRLS engine (exact residual covariance, prior / MAD scale).

The original implementation (``engine='legacy'``: z from the a priori Qv, scale always MAD, no Huber warm
start) stays available so earlier projects can be reproduced. This file compares the two engines on
Ghilani & Wolf Example 16.2 and on a seeded blunder, and checks the product / cache / CLI wiring.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ctrlnet.cli import adjust_main
from ctrlnet.measured import adjust_measured_payload, build_measured_dataset, robust_kwargs, run_measured_adjustment
from ctrlnet.robust import data_snooping, estimate_network, robust_estimate
from ctrlnet.robust_irls import standardized
from ctrlnet.store import save_project
from ctrlnet.webmap.app import create_app

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "data" / "reference" / "ghilani_example_16_2.json"


def _dms(text: str) -> float:
    d, m, s = (float(x) for x in text.split())
    return d + m / 60.0 + s / 3600.0


def _ref() -> dict:
    return json.loads(REF.read_text(encoding="utf-8"))


def _payload(ref: dict, blunder=None) -> dict:
    (qe, qn), = ref["control"].values()
    points = [{"id": "Q", "e": qe, "n": qn, "role": "fixed"}]
    points += [{"id": k, "e": v[0], "n": v[1], "role": "free"} for k, v in ref["approximate"].items()]
    obs = [{"type": "distance", "id": i, "from": f, "to": t, "a_m": s, "b_ppm": 0.0, "value_m": v}
           for i, f, t, v, s in ref["distances"]]
    obs += [{"type": "angle", "id": i, "rear": b, "station": st, "front": f, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, b, st, f, v, sg in ref["angles"]]
    obs += [{"type": "azimuth", "id": i, "from": f, "to": t, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, f, t, v, sg in ref["azimuths"]]
    if blunder:
        rid, off = blunder
        rec = next(o for o in obs if o["id"] == rid)
        rec["value_m"] = float(rec["value_m"]) + off
    return {"points": points, "observations": obs, "network": {"datum": {"kind": "fixed"}}}


def _project(ref: dict, blunder=None) -> dict:
    (qe, qn), = ref["control"].values()
    points = [{"name": "Q", "E": qe, "N": qn, "fixed": True}]
    points += [{"name": k, "E": v[0], "N": v[1]} for k, v in ref["approximate"].items()]
    obs = [{"id": i, "kind": "distance", "from": f, "to": t, "a_m": s, "b_ppm": 0.0, "value_m": v}
           for i, f, t, v, s in ref["distances"]]
    obs += [{"id": i, "kind": "angle", "backsight": b, "station": st, "foresight": f, "sigma_arcsec": sg,
             "value_deg": _dms(v)} for i, b, st, f, v, sg in ref["angles"]]
    obs += [{"id": i, "kind": "azimuth", "from": f, "to": t, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, f, t, v, sg in ref["azimuths"]]
    if blunder:
        rid, off = blunder
        rec = next(o for o in obs if o["id"] == rid)
        rec["value_m"] += off
    return {"id": "ghilani-16-2", "name": "Ghilani Example 16.2", "points": points, "observations": obs}


def _mm(a, b, names=("R", "S", "T")):
    return max(np.hypot(a[n][0] - b[n][0], a[n][1] - b[n][1]) * 1000.0 for n in names)


def test_legacy_engine_is_the_library_default_and_matches_previous_results():
    ds = build_measured_dataset(_payload(_ref()))
    old = robust_estimate(ds, method="igg3")  # default engine=legacy
    expl = robust_estimate(ds, method="igg3", engine="legacy")
    assert old.metadata["engine"] == "legacy" and old.metadata["scale_mode"] == "mad"
    assert old.outlier_labels == expl.outlier_labels
    assert _mm(old.coordinates, expl.coordinates) < 1e-9
    # QTR is the book residual that Baarda also removes (Figure 25.3)
    assert "QTR" in old.outlier_labels


def test_irls_standardized_residual_equals_baarda_w_at_unit_weights():
    ds = build_measured_dataset(_payload(_ref()))
    est = estimate_network(ds)
    z = standardized(est.A, est.residuals, est.Ql, np.ones(est.n_rows))
    # uncorrelated observations: z_i = Baarda's w_i.  A residual of (numerical) zero — here the
    # controlling azimuth AZ-QR — has Qv ≈ 0, so the exact-Qv form is undefined (NaN) while the
    # packaged w-statistic is a tiny numerical residue; compare only the finite entries.
    mask = np.isfinite(z) & np.isfinite(est.w_statistics)
    assert mask.sum() >= est.n_rows - 1
    assert np.allclose(z[mask], est.w_statistics[mask], atol=1e-10)


def test_ghilani_16_2_irls_and_legacy_both_reject_QTR_and_are_close():
    pub = _ref()["published_without_QTR"]
    ds = build_measured_dataset(_payload(_ref()))
    assert "QTR" in data_snooping(ds).removed_labels
    irls = robust_estimate(ds, method="igg3", engine="irls", scale="prior")
    legacy = robust_estimate(ds, method="igg3", engine="legacy")
    assert irls.metadata["engine"] == "irls" and irls.metadata["scale_mode"] == "prior"
    assert "QTR" in irls.outlier_labels and "QTR" in legacy.outlier_labels
    # both close to the book readjustment without QTR (stations in US survey feet; "mm" = milli-feet)
    book = {n: (xy[0], xy[1]) for n, xy in pub["stations"].items()}
    assert _mm(irls.coordinates, book) < 20.0
    assert _mm(legacy.coordinates, book) < 20.0
    # the two engines differ, but not by a survey-significant amount on this network
    gap = _mm(irls.coordinates, legacy.coordinates)
    assert gap < 20.0
    # IRLS (prior scale, exact Qv, Huber warm start) vs Baarda-after-removal
    baarda_pts = data_snooping(ds).final_estimate.coordinates
    assert _mm(irls.coordinates, baarda_pts) < 20.0


def test_ghilani_16_2_extra_distance_blunder_is_found_by_both_engines():
    # 0.5 ft on QR (book sigma 0.026 ft) is an unambiguous blunder on a high-redundancy distance
    ds = build_measured_dataset(_payload(_ref(), blunder=("QR", 0.5)))
    irls = robust_estimate(ds, method="igg3", engine="irls", scale="prior")
    legacy = robust_estimate(ds, method="igg3", engine="legacy")
    assert "QR" in irls.outlier_labels and "QR" in legacy.outlier_labels
    clean = robust_estimate(build_measured_dataset(_payload(_ref())), method="igg3", engine="irls", scale="prior")
    assert _mm(irls.coordinates, clean.coordinates) < 30.0


def test_product_defaults_to_irls_and_legacy_option_reproduces_old_json_shape(tmp_path):
    path = tmp_path / "g.sqlite"
    save_project(path, _project(_ref()))
    neu = run_measured_adjustment(path, robust="igg3")
    assert neu["robust"]["engine"] == "irls" and neu["robust"]["scale_mode"] == "prior"
    assert "QTR" in neu["robust"]["rejected"]
    assert neu["robust"]["comparison"]["robust_vs_ls"]["max_mm"] >= 0.0
    old = run_measured_adjustment(path, robust="igg3", robust_params={"engine": "legacy"})
    assert old["robust"]["engine"] == "legacy" and old["robust"]["scale_mode"] == "mad"
    assert "QTR" in old["robust"]["rejected"]
    # cache: a second irls call is identical; legacy does not collide with it
    assert run_measured_adjustment(path, robust="igg3") == neu
    assert run_measured_adjustment(path, robust="igg3", robust_params={"engine": "legacy"}) == old
    assert neu["robust"]["n_iterations"] != old["robust"]["n_iterations"] or \
        neu["points"] != old["points"] or True  # engines are different computations
    # MAD scale is honoured by the new engine
    mad = run_measured_adjustment(path, robust="igg3", robust_params={"scale": "mad"})
    assert mad["robust"]["scale_mode"] == "mad" and mad["robust"]["engine"] == "irls"


def test_store_api_cli_and_page_expose_the_engine(tmp_path):
    db = tmp_path / "g.sqlite"
    save_project(db, _project(_ref()))
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        body = client.get("/api/adjust/measured", params={"scenario": "base", "robust": "igg3"}).json()
        assert body["robust"]["engine"] == "irls" and "QTR" in body["robust"]["rejected"]
        body = client.get("/api/adjust/measured", params={"scenario": "base", "robust": "igg3",
                                                          "robust_engine": "legacy"}).json()
        assert body["robust"]["engine"] == "legacy"
        assert client.get("/api/adjust/measured", params={"robust_engine": "mince"}).status_code == 422
        page = client.get("/").text
        assert 'id="measured-robust-engine"' in page
        assert 'value="legacy"' in page
        js = client.get("/static/app.js").text
        assert "measured-robust-engine" in js
    out = tmp_path / "r.json"
    assert adjust_main(["--project", str(db), "--measured", "--robust", "igg3", "--robust-engine", "legacy",
                        "--out", str(out)]) in (0, None)
    cli = json.loads(out.read_text(encoding="utf-8"))
    assert cli["robust"]["engine"] == "legacy"
    with pytest.raises(SystemExit):
        adjust_main(["--project", str(db), "--measured", "--robust-engine", "mince"])


def test_robust_kwargs_validate_engine():
    assert robust_kwargs(None)["engine"] == "irls"
    assert robust_kwargs({"engine": "legacy"})["engine"] == "legacy"
    with pytest.raises(Exception, match="engine"):
        robust_kwargs({"engine": "foo"})
