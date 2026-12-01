"""PDF design report (ctrlnet.pdfreport): print layout, renderer selection, CLI/API wiring."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ctrlnet import pdfreport
from ctrlnet.pdfreport import find_chrome, html_to_pdf, render_print_html
from ctrlnet.reportgen import build_report, default_report_title, write_report

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "sample" / "demo_project.sqlite"


def _renderer_available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return find_chrome() is not None


needs_renderer = pytest.mark.skipif(not _renderer_available(), reason="no Chrome/Chromium or Playwright")


def test_default_titles_follow_network_kind():
    assert default_report_title(None) == default_report_title("planar") == "平面控制网设计报告"
    assert default_report_title("leveling") == "水准网设计报告"
    assert default_report_title("gnss3d") == "GNSS 三维控制网设计报告"
    assert default_report_title("planar+gnss3d+leveling") == "控制网设计报告（平面 + GNSS 三维 + 水准）"


def test_print_layout_has_cover_contents_and_print_css(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy(DEMO, db)
    data = build_report(db, out_dir=tmp_path / "r")
    page = render_print_html(data, data["markdown"], data["html"])
    assert '<section class="cover">' in page and '<section class="toc">' in page and "@page { size: A4" in page
    assert page.index('class="cover"') < page.index('class="toc"') < page.rindex("<h1>" + data["title"])
    heads = [line[3:] for line in data["markdown"].splitlines() if line.startswith("## ")]
    assert len(heads) >= 10 and all(h.replace("*", "").replace("`", "").strip() in page for h in heads)
    assert data["snapshot"]["input_hash"] in page and "EPSG:32650" in page


def test_missing_renderer_is_explained(monkeypatch, tmp_path):
    monkeypatch.setattr(pdfreport, "find_chrome", lambda: None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)  # import fails
    with pytest.raises(RuntimeError, match="CTRLNET_CHROME"):
        html_to_pdf("<html><body>x</body></html>", tmp_path / "x.pdf")
    monkeypatch.undo()
    monkeypatch.setenv("CTRLNET_CHROME", str(tmp_path / "nope"))
    with pytest.raises(RuntimeError, match="不存在"):
        find_chrome()


@needs_renderer
def test_write_report_pdf_and_api(tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "demo.sqlite"
    shutil.copy(DEMO, db)
    data = write_report(db, tmp_path / "r", docx=False, pdf=True)
    pdf = Path(data["pdf_path"])
    assert pdf.read_bytes()[:5] == b"%PDF-" and data["pdf_renderer"] in ("playwright", "chrome-cli")
    if shutil.which("pdfinfo") and shutil.which("pdftotext"):
        info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
        assert "A4" in info and int(info.split("Pages:")[1].split()[0]) >= 10
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        assert "目录" in text and "平面控制网设计报告" in text and "实测平差" in text
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        res = client.get("/api/report", params={"format": "pdf"})
        assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
        assert res.content[:5] == b"%PDF-" and ".pdf" in res.headers["content-disposition"]


def test_api_pdf_without_renderer_is_503(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from ctrlnet.webmap.app import create_app
    db = tmp_path / "demo.sqlite"
    shutil.copy(DEMO, db)
    monkeypatch.setattr(pdfreport, "find_chrome", lambda: None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with TestClient(create_app(db, thesis_db=tmp_path / "t.sqlite")) as client:
        res = client.get("/api/report", params={"format": "pdf"})
        assert res.status_code == 503 and "CTRLNET_CHROME" in res.json()["detail"]


def test_hybrid_project_report_title(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from mixed_fixtures import build_hybrid
    db = tmp_path / "hyb.sqlite"
    build_hybrid(db, seed=7)
    data = build_report(db, out_dir=tmp_path / "r")
    assert data["title"].startswith("控制网设计报告（") and "水准" in data["title"] and "GNSS" in data["title"]


def test_report_measured_section_follows_hybrid_model(tmp_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from mixed_fixtures import build_hybrid
    db = tmp_path / "hyb.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    sep = build_report(db, out_dir=tmp_path / "a")
    assert sep["measured"] is None and "--measured-model hybrid" in sep["measured_note"]
    hyb = build_report(db, out_dir=tmp_path / "b", measured_model="hybrid", measured_zeta="plane")
    md = hyb["markdown"]
    assert hyb["measured"]["network_type"] == "hybrid" and "### 12.1 高程异常模型" in md
    assert "剔除：L34" in md and "--measured-model hybrid --measured-zeta plane" in md
    assert (tmp_path / "b" / "assets" / "measured_statistics.png").exists()
