"""PDF design report (ctrlnet.pdfreport): print layout, renderer selection, CLI/API wiring."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ctrlnet import pdfreport
from ctrlnet.pdfreport import find_chrome, html_to_pdf, render_print_html, section_pages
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
    assert pdf.read_bytes()[:5] == b"%PDF-"
    assert data["pdf_renderer"] in ("playwright", "chrome-cli", "playwright+toc", "chrome-cli+toc")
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


def test_contents_entries_link_to_numbered_sections(tmp_path):
    db = tmp_path / "demo.sqlite"
    shutil.copy(DEMO, db)
    data = build_report(db, out_dir=tmp_path / "r")
    page = render_print_html(data, data["markdown"], data["html"], {"sec-1": 3, "sec-2": 4})
    toc = page[page.index('class="toc"'):page.index("</section>", page.index('class="toc"'))]
    n = data["html"].count("<h2>")
    assert n >= 10 and toc.count('<a href="#sec-') == n and page.count('<h2 id="sec-') == n
    assert '<a href="#sec-1"><span class="t">' in toc and '<span class="pg">3</span>' in toc
    assert '<span class="pg">4</span>' in toc and toc.count('<span class="pg"></span>') == n - 2


@needs_renderer
def test_pdf_contents_page_numbers_match_the_pages(tmp_path):
    pytest.importorskip("pypdf")
    if not (shutil.which("pdftotext") and shutil.which("pdfinfo")):
        pytest.skip("poppler-utils needed to read page texts")
    db = tmp_path / "demo.sqlite"
    shutil.copy(DEMO, db)
    data = write_report(db, tmp_path / "r", docx=False, pdf=True)
    pdf = Path(data["pdf_path"])
    assert data["pdf_renderer"].endswith("+toc"), data["pdf_renderer"]
    pages = section_pages(pdf)
    titles = [line[3:].replace("*", "").replace("`", "").strip()
              for line in data["markdown"].splitlines() if line.startswith("## ")]
    assert len(pages) == len(titles) >= 10
    n_pages = int(subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
                  .split("Pages:")[1].split()[0])

    def text(p):
        return subprocess.run(["pdftotext", "-layout", "-f", str(p), "-l", str(p), str(pdf), "-"],
                              capture_output=True, text=True).stdout

    toc_text = text(2)
    assert "目录" in toc_text
    prev = 2
    for k, title in enumerate(titles, 1):
        p = pages[f"sec-{k}"]
        assert prev <= p <= n_pages  # sections in order, after the contents page
        prev = p
        # the heading is on the page the contents state ...
        assert title[:12] in text(p).replace("\n", " "), (k, title, p)
        # ... and the contents line ends with that number
        line = next(ln for ln in toc_text.splitlines() if title[:12] in ln)
        assert line.rstrip().endswith(str(p)), (line, p)


def test_write_pdf_never_prints_unchecked_numbers(monkeypatch, tmp_path):
    """Renderer stub: destinations missing, unstable or unreadable -> contents without numbers."""
    data = {"markdown": "## A\n## B\n", "html": "<html><head><style></style></head><body><main>\n"
            "<h1>T</h1><h2>A</h2><h2>B</h2></main></body></html>", "project": {}, "scenario": {}}
    rendered = []

    def fake_render(html_text, out, footer=""):
        rendered.append(html_text)
        Path(out).write_bytes(b"%PDF-1.4 stub")
        return Path(out), "stub"

    monkeypatch.setattr(pdfreport, "html_to_pdf", fake_render)
    for answers, expect_renderer, numbered in (
            ([{"sec-1": 3, "sec-2": 4}, {"sec-1": 3, "sec-2": 4}], "stub+toc", True),  # stable
            ([{"sec-1": 3}], "stub", False),  # a destination missing
            ([None], "stub", False),  # no pypdf / unreadable
            ([{"sec-1": 3, "sec-2": 4}, {"sec-1": 3, "sec-2": 5}, {"sec-1": 3, "sec-2": 6}], "stub", False)):
        rendered.clear()
        seq = iter(answers)
        monkeypatch.setattr(pdfreport, "section_pages", lambda p, seq=seq: next(seq))
        _, renderer = pdfreport.write_pdf(data, tmp_path / "x.pdf")
        assert renderer == expect_renderer
        final = rendered[-1]
        assert ('<span class="pg">3</span>' in final) == numbered and '<a href="#sec-2">' in final
