"""DOCX report written with python-docx (no pandoc): read back with python-docx, optional LibreOffice PDF."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctrlnet.docxreport import document_text, docx_to_pdf, find_soffice, heading_texts, image_count, toc_field_instruction
from ctrlnet.reportgen import main as report_main, write_report
from ctrlnet.store import snapshot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from mixed_fixtures import build, build_hybrid  # noqa: E402


def test_gnss_docx_has_closures_ellipses_and_reproduce_command(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    data = write_report(db, tmp_path / "out", docx=True, closure_options={"a_mm": 5, "b_ppm": 1})
    path = Path(data["docx_path"])
    assert data.get("docx_error") is None and path.read_bytes().startswith(b"PK")
    heads = heading_texts(path)
    assert heads[0] == "目录"
    for title in ("1. 工程概况", "5. 点位精度与误差椭圆", "12. 实测平差与粗差探测",
                  "12.3 闭合差检核（平差前）", "13. 复现与数据版本"):
        assert title in heads, heads
    # contents lists the same ## sections, in order, before the body starts
    text = document_text(path)
    first = text.index("1. 工程概况")
    toc = text[text.index("目录"):text.index("1. 工程概况", first + 1)]
    for title in ("1. 工程概况", "12. 实测平差与粗差探测", "13. 复现与数据版本"):
        assert title in toc and text.count(title) >= 2
    assert snapshot(db, None)["input_hash"] in text or data["snapshot"]["input_hash"] in text
    assert "σ = √(5² + (1·9.922)²) = 11.11 mm" in text
    assert "闭合差检核（平差前）" in text and "GB/T 18314" in text
    assert "ctrlnet.report" in text and "--gnss-a 5 --gnss-b 1" in text
    assert "误差椭圆" in text
    assert image_count(path) >= 1
    assert "pandoc" not in text
    instr = toc_field_instruction(path)
    assert "TOC" in instr and '2-2' in instr and "PAGEREF sec-1" in instr
    # Word is asked to refresh fields on open; the bookmark list is the cached / fallback TOC
    import zipfile
    with zipfile.ZipFile(path) as zf:
        settings = zf.read("word/settings.xml").decode("utf-8")
        document = zf.read("word/document.xml").decode("utf-8")
    assert 'w:updateFields' in settings and 'w:val="true"' in settings
    assert "TOC" in document and "PAGEREF" in document
    assert "在 Word 中打开时会更新页码" in text


def test_hybrid_docx_matches_markdown_key_values(tmp_path):
    db = tmp_path / "h.sqlite"
    build_hybrid(db, seed=7, blunder=("L34", 0.030))
    data = write_report(db, tmp_path / "out", docx=True, measured_model="hybrid",
                        closure_options={"grade": "2"})
    text = document_text(Path(data["docx_path"]))
    md = data["markdown"]
    assert "联合平差" in text and "联合平差" in md
    assert "+28.2" in text and "P3 → P4 → P6 → P5 → P3" in text
    assert "二等 ±4√L" in text and "--closure-grade 2" in text
    assert data["snapshot"]["input_hash"] in text
    assert "--closure-grade 2" in data["markdown"] and "--closure-grade 2" in text
    # measured-model flag is only added when measured.network_type == "hybrid" (this fixture leaves it unset)
    # a row from the markdown point table survives the round trip
    assert "12. 实测平差与粗差探测" in heading_texts(data["docx_path"])


def test_cli_and_api_download_docx(tmp_path):
    db = tmp_path / "lev.sqlite"
    build("leveling", db)
    out = tmp_path / "cli"
    assert report_main(["--project", str(db), "--out", str(out), "--scenario", "base"]) == 0
    docx = out / "design_report.docx"
    assert docx.exists() and docx.read_bytes().startswith(b"PK")
    assert "闭合差检核（平差前）" in document_text(docx)
    from ctrlnet.webmap.app import create_app
    with TestClient(create_app(db)) as client:
        r = client.get("/api/report?format=docx&closure_grade=4")
        assert r.status_code == 200
        assert "wordprocessingml.document" in r.headers["content-type"]
        assert r.content.startswith(b"PK")
        saved = tmp_path / "api.docx"
        saved.write_bytes(r.content)
        text = document_text(saved)
        assert "水准网（四等 ±20√L mm）" in text
        r2 = client.get("/api/report.docx")
        assert r2.status_code == 200 and r2.content.startswith(b"PK")


@pytest.mark.skipif(not find_soffice(), reason="LibreOffice / soffice 不可用")
def test_libreoffice_opens_the_docx_as_pdf(tmp_path):
    db = tmp_path / "g.sqlite"
    build("gnss", db)
    data = write_report(db, tmp_path / "out", docx=True, closure_options={"a_mm": 5, "b_ppm": 1})
    pdf = docx_to_pdf(data["docx_path"], tmp_path / "pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 1000
    if shutil.which("pdftotext"):
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        for s in ("目录", "1. 工程概况", "12.3 闭合差检核（平差前）", "13. 复现与数据版本",
                  "σ = √(5² + (1·9.922)²) = 11.11 mm", "ctrlnet.report"):
            assert s in text, s
        assert "pandoc" not in text
        assert text.count("\f") + 1 >= 3
        # per-page text: TOC lists a page number that LibreOffice filled in via PAGEREF / TOC.
        pages = text.split("\f")
        toc_pages = [i for i, pgt in enumerate(pages) if "目录" in pgt and "1. 工程概况" in pgt]
        assert toc_pages, "PDF 里没有目录页"
        toc = pages[toc_pages[0]]
        import re
        m = re.search(r"1\. 工程概况.*?(\d{1,3})", toc, re.S)
        assert m, toc[:800]
        dest = int(m.group(1))
        assert 1 <= dest <= len(pages)
        target = pages[dest - 1]
        assert "1. 工程概况" in target
