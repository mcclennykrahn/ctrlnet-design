"""Measured-adjustment section (12) of the design report (Markdown / HTML / DOCX)."""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from ctrlnet.measured import MeasuredDataError
from ctrlnet.reportgen import main as report_main, write_report
from ctrlnet.store import save_project

REF = Path(__file__).resolve().parents[1] / "data" / "reference" / "ghilani_example_16_2.json"


def _dms(text: str) -> float:
    d, m, s = (float(x) for x in text.split())
    return d + m / 60 + s / 3600


@pytest.fixture()
def ghilani_db(tmp_path: Path) -> Path:
    ref = json.loads(REF.read_text(encoding="utf-8"))
    pts = [{"name": "Q", "E": 1000.0, "N": 1000.0, "fixed": True}]
    pts += [{"name": k, "E": v[0], "N": v[1]} for k, v in ref["approximate"].items()]
    obs = [{"id": i, "kind": "distance", "from": f, "to": t, "a_m": s, "b_ppm": 0.0, "value_m": v}
           for i, f, t, v, s in ref["distances"]]
    obs += [{"id": i, "kind": "angle", "backsight": b, "station": st, "foresight": f, "sigma_arcsec": sg,
             "value_deg": _dms(v)} for i, b, st, f, v, sg in ref["angles"]]
    obs += [{"id": i, "kind": "azimuth", "from": f, "to": t, "sigma_arcsec": sg, "value_deg": _dms(v)}
            for i, f, t, v, sg in ref["azimuths"]]
    path = tmp_path / "g.sqlite"
    save_project(path, {"id": "g", "name": "Ghilani 16.2", "points": pts, "observations": obs})
    return path


@pytest.fixture()
def design_only_db(tmp_path: Path) -> Path:
    path = tmp_path / "d.sqlite"
    save_project(path, {"id": "d", "name": "design", "points": [
        {"name": "A", "E": 0, "N": 0, "fixed": True}, {"name": "B", "E": 100, "N": 0, "fixed": True},
        {"name": "C", "E": 50, "N": 80}], "observations": [
        {"id": "d1", "kind": "distance", "from": "A", "to": "C"}, {"id": "d2", "kind": "distance", "from": "B", "to": "C"},
        {"id": "a1", "kind": "angle", "backsight": "B", "station": "A", "foresight": "C"}]})
    return path


def test_report_contains_measured_section(ghilani_db: Path, tmp_path: Path):
    data = write_report(ghilani_db, tmp_path / "out", docx=False)
    text = Path(data["markdown_path"]).read_text(encoding="utf-8")
    assert "## 12. 实测平差与粗差探测" in text and "## 13. 复现与数据版本" in text
    assert "第 12 节为观测值的实测平差" in text
    assert "剔除：QTR" in text and "已剔除" in text
    assert "验后 σ̂0 = 0.353" in text and "单位权方差 0.1243" in text
    assert "多余观测 12" in text and "拒绝" in text and "通过" in text
    assert "0.0010 ″" in text and "σ=0.0010″" in text  # azimuth σ 0.001″ not rounded to 0
    assert "### 12.1 平差坐标" in text and "| R |" in text and "### 12.2 观测残差与检验" in text
    assert "![实测平差检验统计量](assets/measured_statistics.png)" in text
    assert (tmp_path / "out" / "assets" / "measured_statistics.png").exists()
    html = Path(data["html_path"]).read_text(encoding="utf-8")
    assert "实测平差与粗差探测" in html and html.count("data:image/png;base64,") >= 3


def test_report_without_measured_values_explains(design_only_db: Path, tmp_path: Path):
    data = write_report(design_only_db, tmp_path / "out", docx=False)
    text = Path(data["markdown_path"]).read_text(encoding="utf-8")
    assert "## 12. 实测平差与粗差探测" in text and "未做实测平差" in text and "ctrlnet import" in text
    assert "本报告为设计态/先验精度" in text
    with pytest.raises(MeasuredDataError):
        write_report(design_only_db, tmp_path / "out2", docx=False, measured="on")
    off = write_report(design_only_db, tmp_path / "out3", docx=False, measured="off")
    assert "未启用" in Path(off["markdown_path"]).read_text(encoding="utf-8")


def test_large_observation_table_is_truncated(tmp_path: Path):
    import math
    pts = [{"name": "A", "E": 0.0, "N": 0.0, "fixed": True}, {"name": "B", "E": 100.0, "N": 0.0, "fixed": True}]
    obs = []
    for k in range(1, 26):
        name = f"P{k}"
        e, n = 10.0 * k, 50.0 + (k % 5) * 7.0
        pts.append({"name": name, "E": e, "N": n})
        for ref, (re_, rn) in (("A", (0.0, 0.0)), ("B", (100.0, 0.0))):
            obs.append({"id": f"{ref}{name}", "kind": "distance", "from": ref, "to": name,
                        "value_m": math.hypot(e - re_, n - rn) + (0.001 if k % 2 else -0.001)})
    path = tmp_path / "big.sqlite"
    save_project(path, {"id": "big", "name": "big", "points": pts, "observations": obs})
    data = write_report(path, tmp_path / "out", docx=False, measured="on")
    text = Path(data["markdown_path"]).read_text(encoding="utf-8")
    section = text.split("### 12.2")[1].split("### 12.3")[0].split("## 13.")[0]
    assert "共 50 条" in section and section.count("\n| ") - 1 == 40
    ell = text.split("### 12.3 误差椭圆与相对精度")[1].split("## 13.")[0]  # 25 points, 50 relative pairs
    assert "相对椭圆共 50 条，仅列出" in ell and "ellipse-csv" in ell


def test_report_cli_measured_flags(ghilani_db: Path, tmp_path: Path):
    assert report_main(["--project", str(ghilani_db), "--out", str(tmp_path / "o"), "--no-docx",
                        "--measured-test", "tau"]) == 0
    text = (tmp_path / "o" / "design_report.md").read_text(encoding="utf-8")
    assert "Pope τ" in text and "剔除：QTR" in text


@pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc not installed")
def test_docx_contains_measured_section(ghilani_db: Path, tmp_path: Path):
    data = write_report(ghilani_db, tmp_path / "out", docx=True)
    assert data["docx_path"], data.get("docx_error")
    with zipfile.ZipFile(data["docx_path"]) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
        media = [n for n in zf.namelist() if n.startswith("word/media/")]
    assert "实测平差与粗差探测" in xml and "QTR" in xml and len(media) >= 3
