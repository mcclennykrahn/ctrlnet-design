"""Closure-check subsection (§12.n 闭合差检核（平差前）) in the Markdown / HTML report, CLI and web API."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.closures import ClosureError, closures_from_payload, normalize_closure_options
from ctrlnet.reportgen import build_report, main as report_main
from ctrlnet.store import snapshot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from mixed_fixtures import build, build_hybrid  # noqa: E402


def _sections(md):
    return [ln for ln in md.splitlines() if ln.startswith("### 12.")]


def test_gnss_report_section_matches_closure_module(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    data = build_report(db, out_dir=tmp_path / "out", closure_options={"a_mm": 5, "b_ppm": 1})
    md = data["markdown"]
    secs = _sections(md)
    assert secs[-1] == "### 12.3 闭合差检核（平差前）" and secs[-2].endswith("误差椭圆与相对精度"), secs
    ref = closures_from_payload(snapshot(db, None)["payload"], a_mm=5, b_ppm=1)["networks"][0]
    body = md[md.index("### 12.3 闭合差检核"):md.index("## 13.")]
    assert "#### GNSS 三维网" in body and "σ = √(5² + (1·9.922)²) = 11.11 mm" in body
    rows = [ln for ln in body.splitlines() if ln.startswith("| 环 ") or ln.startswith("| 附合 ") or ln.startswith("| 重复 ")]
    assert len(rows) == len(ref["loops"]) + len(ref["repeats"]) == 9
    for lp, row in zip(ref["loops"], rows):
        assert lp["route"] in row and f"{lp['ws_mm']:.1f}" in row
    assert "--gnss-a 5 --gnss-b 1" in md  # reproduce command carries the non-default receiver accuracy
    assert "闭合差检核（平差前）" in data["html"] and "<h4" in data["html"]


def test_hybrid_grade_and_blunder(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    md3 = build_report(db, out_dir=tmp_path / "o3")["markdown"]
    md2 = build_report(db, out_dir=tmp_path / "o2", closure_options={"grade": "2"})["markdown"]
    assert "#### 水准网（三等 ±12√L mm）" in md3 and "**超限**" not in md3.split("闭合差检核（平差前）")[1]
    assert "--closure-grade" not in md3
    part = md2.split("闭合差检核（平差前）")[1].split("## 13.")[0]
    bad = [ln for ln in part.splitlines() if "**超限**" in ln]
    assert len(bad) == 1 and "P3 → P4 → P6 → P5 → P3" in bad[0] and "+28.2" in bad[0], bad
    assert "#### 水准网（二等 ±4√L mm）" in part and "--closure-grade 2" in md2


def test_planar_only_report_has_no_closure_section(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy(ROOT / "data" / "sample" / "demo_project.sqlite", db)
    md = build_report(db, scenario="dem-all", out_dir=tmp_path / "o")["markdown"]
    assert "闭合差检核" not in md


def test_options_validation_cli_and_api(tmp_path):
    assert normalize_closure_options(None) == {"grade": "3", "a_mm": 10.0, "b_ppm": 5.0, "gnss_rule": "gb18314", "terrain": "plain", "leveling_standard": "gb12898", "gnss_grade": None, "edition": "2024", "max_async_n": None, "mean_length_km": None, "infer_session": True, "min_indep_per_point": None, "min_indep_ratio": None, "min_sessions": None, "min_session_hours": None, "reoccupy_frac": None}
    assert normalize_closure_options({"grade": "二等"})["grade"] == "2"
    assert normalize_closure_options({"grade": "8.5"})["grade"] == "8.5"
    for bad in ({"grade": "x"}, {"a_mm": 0, "b_ppm": 0}, {"a_mm": -1}):
        with pytest.raises(ClosureError):
            normalize_closure_options(bad)
    with pytest.raises(SystemExit):
        report_main(["--closure-grade", "abc"])
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        r = client.get("/api/report?format=md&closure_grade=4")
        assert r.status_code == 200
        sec = re.search(r"### 12\.\d+ 闭合差检核（平差前）", r.text)
        assert sec and "#### 水准网（四等 ±20√L mm）" in r.text[sec.start():]
        assert client.get("/api/report?format=md&closure_grade=abc").status_code == 400
        assert client.get("/api/report?format=md&gnss_a=-1").status_code == 422


def test_closure_failure_becomes_note(tmp_path, monkeypatch):
    import ctrlnet.closures as cl

    def boom(*_a, **_k):
        raise cl.ClosureError("测试失败")
    monkeypatch.setattr(cl, "closures_from_payload", boom)
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    md = build_report(db, out_dir=tmp_path / "o")["markdown"]
    sec = re.search(r"### 12\.\d+ 闭合差检核（平差前）\n\n闭合差无法检核：测试失败", md)
    assert sec, md[-1500:]
