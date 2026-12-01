"""Error-ellipse section of the report (Markdown / HTML; PDF in scripts/test_network_projects_e2e.py)."""
import re

import pytest
from fastapi.testclient import TestClient

from ctrlnet.ellipse_report import ellipse_svg, report_coords, result_ellipse_sets
from ctrlnet.measured import run_measured_adjustment
from ctrlnet.reportgen import build_report, main as report_main
from ctrlnet.store import snapshot
from mixed_fixtures import build, build_hybrid
from test_ellipses import quad  # noqa: F401  (fixture: Ghilani §14.5 quadrilateral)


def _section(md):
    i = md.index("误差椭圆与相对精度", md.index("## 12."))  # §5 has the a-priori (design) section
    return md[md.rindex("\n", 0, i) + 1:md.index("## 13.", i)]


def test_planar_section_numbers(quad, tmp_path):  # noqa: F811
    data = build_report(quad, out_dir=tmp_path, measured_tolerance="20mm+50ppm")
    sec = _section(data["markdown"])
    assert sec.startswith("### 12.3 误差椭圆与相对精度")  # after 12.1 坐标 / 12.2 残差
    ell = data["measured"]["ellipses"]
    for e in ell["points"]:  # table values are the result's (Ghilani §14.5 values are checked in test_ellipses)
        assert f"| {e['name']} | {e['a_mm']:.2f} / {e['b_mm']:.2f} | {e['t_deg']:.1f} |" in sec
    rows = [line for line in sec.splitlines() if re.match(r"\| \S+–\S+ \|", line)]
    assert len(rows) == len(ell["relative"]) == 5
    n_fail = len(ell["tolerance"]["failed"])
    assert sum("**超限**" in r for r in rows) == n_fail
    assert ("全部通过" in sec) == (n_fail == 0)
    svg = data["ellipse_figure"].read_text(encoding="utf-8")
    assert svg.count("<polygon") >= 2 + 5 and "椭圆放大" in svg
    assert "data:image/svg+xml;base64," in data["html"] and "误差椭圆网图" in data["html"]


def test_gnss_and_hybrid_sections(tmp_path):
    g = tmp_path / "g.sqlite"
    build("gnss", g)
    data = build_report(g, out_dir=tmp_path / "g", measured_tolerance="20mm+50ppm")
    sec = _section(data["markdown"])
    assert sec.startswith("### 12.2 误差椭圆与相对精度") and "σU / U95 mm" in sec and "三维 95% 轴 mm" in sec
    assert "检核 11 条，**全部通过**" in sec and "各点本地 ENU" in sec
    assert "--measured-tolerance 20mm+50ppm" in data["markdown"]  # reproducible from §13
    tight = build_report(g, out_dir=tmp_path / "g2", measured_tolerance="1mm+0ppm")
    assert "**超限 11 条**" in _section(tight["markdown"])
    h = tmp_path / "h.sqlite"
    build_hybrid(h, seed=7)
    hd = build_report(h, scenario="base", out_dir=tmp_path / "h", measured_model="hybrid", measured_zeta="plane")
    hs = _section(hd["markdown"])
    assert hs.startswith("### 12.") and "投影网格 E/N + 椭球高 h" in hs and "相对精度限差" not in hs  # no tolerance given
    res = run_measured_adjustment(h, "base", model="hybrid", zeta="plane")
    svg, scale = ellipse_svg(result_ellipse_sets(res), report_coords(res, snapshot(h, "base")["payload"]))
    assert svg and scale >= 1 and svg.count('stroke-dasharray="4 3"') == len(res["ellipses"]["relative"])


def test_api_and_cli_tolerance(tmp_path):
    from ctrlnet.webmap.app import create_app
    g = tmp_path / "g.sqlite"
    build("gnss", g)
    with TestClient(create_app(g, thesis_db=tmp_path / "t.sqlite")) as client:
        ok = client.get("/api/report", params={"format": "md", "tolerance": "20mm+50ppm"})
        assert ok.status_code == 200 and "检核 11 条，**全部通过**" in ok.text
        plain = client.get("/api/report", params={"format": "md"})
        assert plain.status_code == 200 and "误差椭圆与相对精度" in plain.text and "相对精度限差 " not in plain.text
        assert client.get("/api/report", params={"format": "md", "tolerance": "nope"}).status_code == 400
    with pytest.raises(SystemExit):
        report_main(["--project", str(g), "--out", str(tmp_path / "o"), "--measured-tolerance", "nope"])
