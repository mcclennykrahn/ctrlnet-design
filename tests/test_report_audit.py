"""Report / export completeness audit as regression tests (Markdown, HTML, DOCX, reproduction command, exports).

The heavy end-to-end version (PDF through Chromium, DOCX -> PDF through LibreOffice, page images) is
``scripts/audit_reports.py``; here the same cases run without PDF so the suite stays fast.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from report_lint import docx_summary, lint_html, lint_markdown  # noqa: E402

_spec = importlib.util.spec_from_file_location("audit_reports", ROOT / "scripts" / "audit_reports.py")
audit = importlib.util.module_from_spec(_spec)
sys.modules["audit_reports"] = audit
_spec.loader.exec_module(audit)

LIGHT_CASES = ["demo_default", "demo_options", "hybrid_joint", "hybrid_separate", "mixed", "leveling", "repeats_trig", "gnss_joint_f", "empty"]


@pytest.fixture(scope="module")
def audited(tmp_path_factory):
    root = tmp_path_factory.mktemp("audit")
    return {name: (audit.audit_case(name, root, light=True), root / name) for name in LIGHT_CASES}


@pytest.mark.parametrize("name", LIGHT_CASES)
def test_report_case_is_clean(audited, name):
    """Structure lint (tables, headings, tokens, images), all 13 sections, DOCX tables and the printed reproduction command."""
    res, _ = audited[name]
    assert res["problems"] == []
    assert res["sections"] == [str(n) for n in range(1, 14)]


def _md(audited, name):
    d = audited[name][1]
    return (d / "out" / "design_report.md").read_text(encoding="utf-8") if name != "demo_options" else (d / "out" / "r1.md").read_text(encoding="utf-8")


def test_hybrid_report_summary_and_tables_are_filled(audited):
    md = _md(audited, "hybrid_joint")
    assert "方案点数 6（含固定/约束 3），观测数 21（GNSS 三维基线 7、水准高差 6、距离 4、水平角 4）" in md
    sec = md.split("### 2.1 控制点")[1].split("### 2.2")[0]
    assert sec.count("\n| P") == 6  # every point listed, with its role
    assert "σX/σY/σZ = 3.00 / 3.00 / 6.00 mm" in md  # GNSS prior from the baseline covariance
    assert "σ=1.50 mm/√km" in md  # levelling prior
    assert "ΔX " in md and "ΔZ " in md  # GNSS observed vector
    assert "| 点 / 观测 |" not in md and "没有可单独求解的平面设计" in md
    assert "最大点位中误差 0.000" not in md and "λ0=—" not in md


def test_hybrid_reproduction_command_is_complete(audited):
    md = _md(audited, "hybrid_joint")
    cmd = re.search(r"```bash\n(.*?)\n```", md, flags=re.S).group(1)
    for token in ("--measured-model hybrid", "--measured-zeta plane", "--vce helmert", "--vce-reference distance",
                  "--measured-tolerance 12mm+2ppm", "--measured-reliability-alpha 0.01", "--measured-reliability-power 0.9",
                  "--confidence 90"):
        assert token in cmd, token
    assert "demo_project.sqlite" not in md and "缓存在工程文件" in md


def test_reproduction_command_carries_title_and_measured_off(audited):
    md = _md(audited, "demo_options")
    cmd = re.search(r"```bash\n(.*?)\n```", md, flags=re.S).group(1)
    assert "--title" in cmd and "--measured off" in cmd and "--confidence 99" in cmd


def test_section_13_is_a_real_heading(audited):
    for name in LIGHT_CASES:
        md = _md(audited, name)
        assert re.search(r"\n\n## 13\. 复现与数据版本\n", md), name


def test_no_negative_zero_or_none_in_any_report(audited):
    for name in LIGHT_CASES:
        md = _md(audited, name)
        assert not re.search(r"(?<![\d.\w])-0\.0+(?![\d.])", re.sub(r"```.*?```", "", md, flags=re.S)), name
        assert not re.search(r"\bNone\b", md), name


def test_normalize_negative_zero_keeps_code_blocks():
    from ctrlnet.reportgen import _normalize_negative_zero
    out = _normalize_negative_zero(["x -0.00 mm | -0.0000 | -0.5 | a-0.00", "```bash", "--k -0.0", "```", "-0.000"])
    assert out == ["x 0.00 mm | 0.0000 | -0.5 | a-0.00", "```bash", "--k -0.0", "```", "0.000"]


def test_vce_iteration_table_has_no_stray_pipes(audited):
    lines = _md(audited, "hybrid_joint").splitlines()
    i = next(k for k, line in enumerate(lines) if line.startswith("| 轮 |"))
    n = lines[i].count("|")
    assert n == lines[i + 1].count("|") == lines[i + 2].count("|") and "max ∣ŝ−1∣" in lines[i]


def test_docx_tables_right_align_numbers_and_repeat_header(audited):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    doc = Document(str(audited["hybrid_joint"][1] / "out" / "design_report.docx"))
    obs = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "#" and "先验精度" in t.rows[0].cells[3].text)
    assert obs.rows[3].cells[5].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT  # r_i column ("---:")
    assert obs.rows[3].cells[1].paragraphs[0].alignment != WD_ALIGN_PARAGRAPH.RIGHT
    assert obs.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    widths = [int(g.get(qn("w:w"))) for g in obs._tbl.tblGrid.findall(qn("w:gridCol"))]
    assert abs(sum(widths) - 17 * 567) < 20 and widths[5] < widths[3]  # r_i is narrower than the prior-precision text column
    assert docx_summary(audited["hybrid_joint"][1] / "out" / "design_report.docx")["tables"] >= 20


def test_docx_embeds_the_svg_ellipse_figures(audited):
    pytest.importorskip("playwright")
    res, d = audited["demo_default"]
    md = (d / "out" / "design_report.md").read_text(encoding="utf-8")
    assert ".svg" in md and (d / "out" / "assets" / "design_ellipses.png").exists()
    assert res["docx"]["images"] == len(re.findall(r"^!\[", md, flags=re.M))


def test_cover_counts_follow_the_scenario_not_the_planar_design(audited):
    from ctrlnet.pdfreport import cover_rows
    data = {"project": {}, "scenario": {}, "selected": {"summary": {"n_points": 0, "n_observations": 13}},
            "point_rows": [[0]] * 6, "observation_rows": [[0]] * 21}
    assert dict(cover_rows(data))["点 / 观测"] == "6 / 21"


def test_hybrid_with_tau_is_an_error_not_a_silent_skip(tmp_path):
    from ctrlnet.reportgen import build_report
    from mixed_fixtures import build_hybrid
    proj = tmp_path / "h.sqlite"
    build_hybrid(proj, seed=7)
    with pytest.raises(Exception, match="Baarda w"):
        build_report(proj, out_dir=tmp_path / "o", measured_model="hybrid", measured_zeta="plane", measured_test="tau")


def test_hybrid_obs_csv_has_mdb_and_unit(tmp_path):
    from ctrlnet.fieldio import export_project_measured
    from ctrlnet.measured import run_measured_adjustment
    from mixed_fixtures import build_hybrid
    proj = tmp_path / "h.sqlite"
    build_hybrid(proj, seed=7)
    run_measured_adjustment(proj, "base", model="hybrid", zeta="plane")
    text = export_project_measured(proj, "base", "obs-csv", model="hybrid", zeta="plane")[0].splitlines()
    assert text[0] == "id,kind,label,residual,unit,statistic,redundancy,mdb,mdb_unit,status,value,value_unit,sigma,sigma_unit"
    gx = next(line for line in text if line.startswith("G12.X,")).split(",")
    lev = next(line for line in text if line.startswith("L23,")).split(",")
    assert gx[4] == "mm" and float(gx[7]) > 0 and gx[8] == "mm"
    assert lev[8] == "mm" and float(lev[7]) > 0
    ang = next(line for line in text if line.startswith("A465,")).split(",")
    assert ang[4] == "arcsec" and ang[8] == "arcsec"


def test_report_cli_levelling_datum_options_are_reproduced(tmp_path):
    from ctrlnet.reportgen import build_report
    from mixed_fixtures import build_hybrid
    proj = tmp_path / "h.sqlite"
    build_hybrid(proj, seed=7)
    data = build_report(proj, out_dir=tmp_path / "o", measured_model="hybrid", measured_zeta="plane",
                        leveling_datum="quasi", quasi_stable=["P2", "P3"])
    cmd = re.search(r"```bash\n(.*?)\n```", data["markdown"], flags=re.S).group(1)
    assert "--leveling-datum quasi" in cmd and "--quasi-stable P2,P3" in cmd
