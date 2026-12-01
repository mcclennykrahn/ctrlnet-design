"""Validation of the measured adjustment against a published textbook example.

Source: C. D. Ghilani and P. R. Wolf, *Adjustment Computations: Spatial Data Analysis*,
4th ed., Wiley, 2006 — Example 16.2 (Table 16.2 p. 293; program output pp. 299-300 and
Figure 25.2 p. 494) and its readjustment without angle QTR (Figure 25.3, p. 495).
Input data and published numbers are transcribed in
``data/reference/ghilani_example_16_2.json``.

Conventions: X = Easting, Y = Northing (US survey feet; the unit does not change the
least-squares solution, so ctrlnet's "mm" outputs are milli-feet here).  Ghilani's residual
is ``adjusted - observed``; ctrlnet's is ``observed - adjusted``, so signs are flipped before
comparison.  Published values are rounded (coordinates 0.01 ft, distance residuals
0.0001 ft, angle residuals 0.01", reference variance 2-4 significant digits), and each
tolerance is about half a unit of the last published digit.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctrlnet.measured import adjust_measured_payload, build_measured_dataset, run_measured_adjustment
from ctrlnet.robust import chi2_critical, data_snooping, tau_critical
from ctrlnet.store import save_project

REF = Path(__file__).resolve().parents[1] / "data" / "reference" / "ghilani_example_16_2.json"
RHO = 206264.80624709636


def _dms(text: str) -> float:
    d, m, s = (float(x) for x in text.split())
    return d + m / 60.0 + s / 3600.0


@pytest.fixture(scope="module")
def ref() -> dict:
    return json.loads(REF.read_text(encoding="utf-8"))


def _payload(ref: dict) -> dict:
    (qe, qn), = ref["control"].values()
    points = [{"id": "Q", "e": qe, "n": qn, "role": "fixed"}]
    points += [{"id": k, "e": v[0], "n": v[1], "role": "free"} for k, v in ref["approximate"].items()]
    obs = [{"type": "distance", "id": i, "from": f, "to": t, "a_m": s, "b_ppm": 0.0, "value_m": v}
           for i, f, t, v, s in ref["distances"]]
    obs += [{"type": "angle", "id": i, "rear": b, "station": st, "front": f, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, b, st, f, v, sg in ref["angles"]]
    obs += [{"type": "azimuth", "id": i, "from": f, "to": t, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, f, t, v, sg in ref["azimuths"]]
    return {"points": points, "observations": obs, "network": {"datum": {"kind": "fixed"}}}


def _project(ref: dict) -> dict:
    (qe, qn), = ref["control"].values()
    points = [{"name": "Q", "E": qe, "N": qn, "fixed": True}]
    points += [{"name": k, "E": v[0], "N": v[1]} for k, v in ref["approximate"].items()]
    obs = [{"id": i, "kind": "distance", "from": f, "to": t, "a_m": s, "b_ppm": 0.0, "value_m": v}
           for i, f, t, v, s in ref["distances"]]
    obs += [{"id": i, "kind": "angle", "backsight": b, "station": st, "foresight": f, "sigma_arcsec": sg,
             "value_deg": _dms(v)} for i, b, st, f, v, sg in ref["angles"]]
    obs += [{"id": i, "kind": "azimuth", "from": f, "to": t, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, f, t, v, sg in ref["azimuths"]]
    return {"id": "ghilani-16-2", "name": "Ghilani Example 16.2", "points": points, "observations": obs}


def test_full_adjustment_matches_example_16_2(ref):
    pub = ref["published_full"]
    ds = build_measured_dataset(_payload(ref))
    est = data_snooping(ds, test="w", datum="fixed", approximate=dict(ds.true_coordinates)).initial_estimate
    assert est.dof == pub["redundancy"] == 13
    assert est.sigma0_hat ** 2 == pytest.approx(pub["reference_variance"], abs=0.005)
    for name, (x, y, _sx, _sy) in pub["stations"].items():
        E, N = est.coordinates[name]
        assert E == pytest.approx(x, abs=0.006) and N == pytest.approx(y, abs=0.006)
    res = dict(zip(est.row_labels, est.residuals))
    for label, v in pub["distance_residuals_ft"].items():
        assert -res[label] == pytest.approx(v, abs=0.00006), label
    for label, v in pub["angle_residuals_arcsec"].items():
        assert -res[label] * RHO == pytest.approx(v, abs=0.006), label
    assert abs(res["AZ-QR"]) * RHO < 1e-6


def test_data_snooping_removes_QTR_and_matches_figure_25_3(ref):
    pub = ref["published_without_QTR"]
    result = adjust_measured_payload(_payload(ref))  # Baarda w, alpha 0.001 (|w| > 3.29)
    assert result["global_test_initial"]["passed"] is False  # chi2 = 13 * 2.20 rejects at 5 %
    assert result["snooping"]["removed"] == ["QTR"]
    assert result["dof"] == pub["redundancy"] == 12
    assert result["sigma0_hat"] ** 2 == pytest.approx(pub["reference_variance"], abs=0.00006)
    assert result["global_test"]["passed"]
    pts = {p["name"]: p for p in result["points"]}
    for name, (x, y, sx, sy) in pub["stations"].items():
        assert pts[name]["E"] == pytest.approx(x, abs=0.006) and pts[name]["N"] == pytest.approx(y, abs=0.006)
        # a posteriori standard deviations (ctrlnet "mm" == milli-feet here)
        assert pts[name]["sigma_E_mm"] / 1000 == pytest.approx(sx, abs=0.0006)
        assert pts[name]["sigma_N_mm"] / 1000 == pytest.approx(sy, abs=0.0006)
    obs = {o["id"]: o for o in result["observations"]}
    assert obs["QTR"]["status"] == "removed"
    for label, v in pub["distance_residuals_ft"].items():
        assert -obs[label]["residual"] / 1000 == pytest.approx(v, abs=0.00006), label
        assert obs[label]["redundancy"] == pytest.approx(pub["distance_redundancy"][label], abs=0.0006)
        assert obs[label]["statistic"] == pytest.approx(abs(pub["distance_std_residual"][label]), abs=0.0006)
    for label, v in pub["angle_residuals_arcsec"].items():
        assert -obs[label]["residual"] == pytest.approx(v, abs=0.006), label
        assert obs[label]["redundancy"] == pytest.approx(pub["angle_redundancy"][label], abs=0.0006)
        assert obs[label]["statistic"] == pytest.approx(abs(pub["angle_std_residual"][label]), abs=0.006)


def test_pope_tau_also_detects_QTR(ref):
    result = adjust_measured_payload(_payload(ref), test="tau")
    assert result["snooping"]["removed"] == ["QTR"]
    # first round: r = 13, tau_c(13, 0.001) ~= 2.81; QTR's tau = w / sigma0_hat ~= 5.20 / 1.48 ~= 3.51.
    # (The previous Student-t critical value t(13, 0.001) ~= 4.22 would have missed it.)
    assert tau_critical(13, 0.001) == pytest.approx(2.8123, abs=1e-3)
    assert result["sigma0_hat"] ** 2 == pytest.approx(0.1243, abs=0.00006)


def test_example_stored_as_project_round_trips(ref, tmp_path):
    path = tmp_path / "ghilani.sqlite"
    save_project(path, _project(ref))
    result = run_measured_adjustment(path)
    assert result["snooping"]["removed"] == ["QTR"]
    assert result["sigma0_hat"] ** 2 == pytest.approx(0.1243, abs=0.00006)


def test_chi2_bounds_match_published_two_tailed_bounds():
    # Example 16.2 output (99 %, 13 dof): 3.57 / 29.82; Figure 25.3 (95 %, 12 dof): 4.40 / 23.34
    assert chi2_critical(13, 0.995) == pytest.approx(3.57, abs=0.005)
    assert chi2_critical(13, 0.005) == pytest.approx(29.82, abs=0.005)
    assert chi2_critical(12, 0.975) == pytest.approx(4.40, abs=0.005)
    assert chi2_critical(12, 0.025) == pytest.approx(23.34, abs=0.005)
