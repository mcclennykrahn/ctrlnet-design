"""Every report format must honour the same options (joint_snooping, repeats), and the hybrid obs-csv carries value / sigma."""
from __future__ import annotations

import csv
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from ctrlnet.store import save_project
from ctrlnet.webmap.app import create_app

from mixed_fixtures import build, build_hybrid
from test_gnss_correlation_project import GPAIRS, _cov_json
from test_repeats import _payload


def _text(fmt: str, content: bytes) -> str:
    if fmt == "docx":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            return z.read("word/document.xml").decode("utf-8")
    return content.decode("utf-8")


@pytest.mark.parametrize("fmt", ["html", "md", "docx"])
def test_joint_snooping_reaches_every_report_format(tmp_path, fmt):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as c:
        assert c.post("/api/observations/session-covariance",
                      json={"scenario": "base", "text": _cov_json(db, GPAIRS)}).status_code == 200
        off = c.get("/api/report", params={"scenario": "base", "format": fmt})
        on = c.get("/api/report", params={"scenario": "base", "format": fmt, "joint_snooping": "chi2"})
        assert off.status_code == on.status_code == 200
        assert "整条基线 T_q" in _text(fmt, on.content)
        assert "整条基线 T_q" not in _text(fmt, off.content)
        if fmt != "docx":
            assert "--measured-joint-snooping chi2" in _text(fmt, on.content)
            assert "--measured-joint-snooping" not in _text(fmt, off.content)


@pytest.mark.parametrize("fmt", ["html", "md", "docx"])
def test_repeats_reach_every_report_format(tmp_path, fmt):
    db = tmp_path / "p.sqlite"
    save_project(db, _payload())
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as c:
        on = c.get("/api/report", params={"format": fmt, "repeats": "mean"})
        off = c.get("/api/report", params={"format": fmt})
        assert on.status_code == off.status_code == 200
        assert "往返 / 对向 / 重复观测" in _text(fmt, on.content)
        assert "往返 / 对向 / 重复观测" not in _text(fmt, off.content)
        if fmt != "docx":
            assert "--measured-repeats mean" in _text(fmt, on.content)


def test_html_report_forwards_options_to_the_renderer(tmp_path, monkeypatch):
    """The HTML branch passes the same measured options as the file branch (guard against a dropped keyword)."""
    import ctrlnet.reportgen as rg
    seen = {}

    def fake(project_path, **kw):
        seen.update(kw)
        return "<html></html>"

    monkeypatch.setattr(rg, "render_html_report", fake)
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as c:
        r = c.get("/api/report", params={"scenario": "base", "format": "html", "joint_snooping": "f",
                                         "repeats": "mean", "max_remove": 1, "reliability_alpha": 0.01})
    assert r.status_code == 200
    assert seen["joint_snooping"] == "f" and seen["repeats"]["mode"] == "mean" and seen["max_remove"] == 1
    assert seen["reliability_alpha"] == 0.01


def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_hybrid_obs_csv_has_value_and_sigma_in_separate_model_units(tmp_path):
    from ctrlnet.fieldio import export_project_measured
    from ctrlnet.hybrid import observation_inputs
    from ctrlnet.store import get_scenario
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    text = export_project_measured(db, "base", "obs-csv", model="hybrid", zeta="plane")[0]
    head = text.splitlines()[0].split(",")
    assert head[:10] == ["id", "kind", "label", "residual", "unit", "statistic", "redundancy", "mdb", "mdb_unit", "status"]
    assert head[10:] == ["value", "value_unit", "sigma", "sigma_unit"]
    rows = {r["id"]: r for r in _rows(text)}
    stored = {o["id"]: o for o in get_scenario(db, "base")["observations"]}
    # distance: value in m, sigma in mm = sqrt(a^2 + (b*L)^2)
    d = rows["D46"]
    o = stored["D46"]
    assert d["value_unit"] == "m" and d["sigma_unit"] == "mm"
    assert float(d["value"]) == pytest.approx(o["value_m"], abs=1e-6)
    expect = (float(o.get("a_m", 0.002)) ** 2 + (float(o.get("b_ppm", 2.0)) * 1e-6 * o["value_m"]) ** 2) ** 0.5 * 1000.0
    assert float(d["sigma"]) == pytest.approx(expect, abs=1e-5)
    # angle: value in degrees, sigma in arcsec
    a = rows["A465"]
    assert a["value_unit"] == "deg" and a["sigma_unit"] == "arcsec"
    assert 0.0 <= float(a["value"]) <= 360.0
    assert float(a["sigma"]) == pytest.approx(float(stored["A465"].get("sigma_arcsec", 1.0)), abs=1e-5)
    # levelling: m / mm
    lv = rows["L23"]
    assert lv["value_unit"] == "m" and lv["sigma_unit"] == "mm" and float(lv["sigma"]) > 0
    assert float(lv["value"]) == pytest.approx(stored["L23"]["value_m"], abs=1e-6)
    # GNSS: three rows, one component of dX/dY/dZ each, sigma mm from the covariance diagonal
    for axis, key, idx in (("X", "dX", 0), ("Y", "dY", 3), ("Z", "dZ", 5)):
        g = rows[f"G12.{axis}"]
        assert g["value_unit"] == "m" and g["sigma_unit"] == "mm"
        assert float(g["value"]) == pytest.approx(stored["G12"][key], abs=1e-6)
        assert float(g["sigma"]) == pytest.approx(float(stored["G12"]["cov"][idx]) ** 0.5 * 1000.0, abs=1e-5)
    # unchanged columns keep their meaning (unit = unit of residual / mdb)
    assert rows["G12.X"]["unit"] == "mm" and rows["A465"]["unit"] == "arcsec"
    assert observation_inputs(stored["D46"])["value_unit"] == "m"


@pytest.mark.parametrize("kind", ["mixed", "leveling"])
def test_hybrid_obs_csv_units_match_the_separate_model_export(tmp_path, kind):
    """The same observations give the same value, value unit and sigma in the separate and hybrid exports.

    Separate columns: ``unit`` is the unit of ``value`` (m | deg), ``sigma`` in mm | arcsec.
    """
    from ctrlnet.fieldio import export_project_measured
    db = tmp_path / "s.sqlite"
    build(kind, db)
    sep = {r["id"]: r for r in _rows(export_project_measured(db, "base", "obs-csv")[0])}
    hyb = {r["id"]: r for r in _rows(export_project_measured(db, "base", "obs-csv", model="hybrid", zeta="none")[0])}
    common = sorted(set(sep) & set(hyb))
    assert len(common) >= 5
    for rid in common:
        assert hyb[rid]["value_unit"] == sep[rid]["unit"]
        assert float(hyb[rid]["value"]) == pytest.approx(float(sep[rid]["value"]), abs=1e-6)
        assert float(hyb[rid]["sigma"]) == pytest.approx(float(sep[rid]["sigma"]), rel=1e-5)


def test_hybrid_obs_csv_old_cached_result_falls_back_to_stored_rows(tmp_path):
    from ctrlnet.fieldio import export_measured
    from ctrlnet.measured import run_measured_adjustment
    from ctrlnet.store import snapshot
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7)
    res = json.loads(json.dumps(run_measured_adjustment(db, "base", model="hybrid", zeta="plane")))
    for o in res["observations"]:
        for k in ("value", "value_unit", "sigma", "sigma_unit"):
            o.pop(k, None)
    text = export_measured(res, snapshot(db, "base")["payload"], "obs-csv")[0]
    rows = {r["id"]: r for r in _rows(text)}
    assert rows["D46"]["value_unit"] == "m" and float(rows["D46"]["sigma"]) > 0
    assert rows["G12.Z"]["sigma_unit"] == "mm"
