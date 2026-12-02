"""DOCX design report from the same Markdown as the HTML/PDF reports, via python-docx (no pandoc).

The body is the Markdown produced by :func:`ctrlnet.reportgen.render_markdown` (tables, figures,
closure checks, ellipses, the reproduction command). A cover and a contents page are added in front. The contents page is a Word TOC field
(``TOC \\o "2-2" \\h \\z \\u``) whose cached result is the bookmark list with ``PAGEREF``
page numbers; Word updates the page numbers on open (``w:updateFields``). The bookmark list
remains as a fallback when the field is not refreshed. Matching the PDF layout.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor, Twips
from docx.table import Table
from docx.text.paragraph import Paragraph

from .pdfreport import cover_rows

EAST_ASIA_FONT = "Noto Sans CJK SC"
ASCII_FONT = "Calibri"
_INLINE = re.compile(r"(\*\*[^*]+?\*\*|`[^`]+?`|\*[^*]+?\*)")
_H2 = re.compile(r"^## (\d+)\. (.+)$")


def write_docx(data: Mapping[str, Any], out_path: Path | str) -> Path:
    """Write ``out_path`` and return it. ``data`` must already contain ``markdown`` and ``out_dir``."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    markdown = str(data.get("markdown") or "")
    if not markdown.strip():
        raise RuntimeError("报告还没有 Markdown，无法生成 DOCX")
    doc = Document()
    _setup_document(doc)
    _add_cover(doc, data)
    body = _body_markdown(markdown)
    _add_contents(doc, _section_heads(body))
    _render_markdown(doc, body, Path(str(data.get("out_dir") or path.parent)))
    doc.save(str(path))
    if not path.exists() or path.stat().st_size < 100:
        raise RuntimeError(f"DOCX 写出失败或文件为空：{path}")
    return path


def document_text(path: Path | str) -> str:
    """Plain text of paragraphs and table cells, for tests to read the file back."""
    doc = Document(str(path))
    parts: List[str] = []
    for block in _iter_blocks(doc):
        if isinstance(block, Paragraph):
            text = "".join(t.text or "" for t in block._p.iter(qn("w:t"))).strip()
            if text:
                parts.append(text)
        else:
            for row in block.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def heading_texts(path: Path | str) -> List[str]:
    doc = Document(str(path))
    return [p.text.strip() for p in doc.paragraphs if p.style and p.style.name.startswith("Heading") and p.text.strip()]


def image_count(path: Path | str) -> int:
    doc = Document(str(path))
    return sum(1 for rel in doc.part.rels.values() if "image" in (rel.reltype or ""))


def find_soffice() -> Optional[str]:
    import shutil
    return shutil.which("soffice") or shutil.which("libreoffice")


def docx_to_pdf(docx_path: Path | str, out_dir: Optional[Path | str] = None) -> Path:
    """Convert a DOCX to PDF with LibreOffice headless. Raises RuntimeError if soffice is missing or fails."""
    import subprocess
    import tempfile

    src = Path(docx_path).resolve()
    dest_dir = Path(out_dir or src.parent).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    exe = find_soffice()
    if not exe:
        raise RuntimeError("未找到 LibreOffice / soffice，无法把 DOCX 转成 PDF 做打开检查")
    with tempfile.TemporaryDirectory(prefix="ctrlnet-lo-") as user:
        completed = subprocess.run(
            [exe, "--headless", "--norestore", "--nolockcheck", f"-env:UserInstallation=file://{user}",
             "--convert-to", "pdf", "--outdir", str(dest_dir), str(src)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
        )
    pdf = dest_dir / (src.stem + ".pdf")
    if completed.returncode != 0 or not pdf.exists() or pdf.stat().st_size < 100:
        err = (completed.stderr or completed.stdout).decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"LibreOffice 未能把 DOCX 转成可打开的 PDF：{err or '无输出'}")
    if pdf.read_bytes()[:5] != b"%PDF-":
        raise RuntimeError(f"LibreOffice 写出的文件不是 PDF：{pdf}")
    return pdf


# ----- document setup ---------------------------------------------------------

def _setup_document(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.0)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    for style_name, size, bold in (("Normal", 11, False), ("Title", 20, True),
                                   ("Heading 1", 16, True), ("Heading 2", 14, True),
                                   ("Heading 3", 12, True), ("Heading 4", 11, True)):
        try:
            style = doc.styles[style_name]
        except KeyError:
            continue
        style.font.size = Pt(size)
        style.font.bold = bold
        style.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
        _set_rpr_fonts(style.element.get_or_add_rPr())
    normal = doc.styles["Normal"]
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    _add_footer(section)
    _enable_update_fields(doc)


def _set_rpr_fonts(rPr) -> None:
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:ascii"), ASCII_FONT)
    rFonts.set(qn("w:hAnsi"), ASCII_FONT)
    rFonts.set(qn("w:eastAsia"), EAST_ASIA_FONT)
    rFonts.set(qn("w:cs"), ASCII_FONT)


def _apply_run_font(run, *, size: Optional[Pt] = None, bold: Optional[bool] = None,
                    italic: Optional[bool] = None, name: Optional[str] = None) -> None:
    if size is not None:
        run.font.size = size
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    run.font.name = name or ASCII_FONT
    rPr = run._element.get_or_add_rPr()
    _set_rpr_fonts(rPr)
    if name:
        rFonts = rPr.find(qn("w:rFonts"))
        rFonts.set(qn("w:ascii"), name)
        rFonts.set(qn("w:hAnsi"), name)


def _add_footer(section) -> None:
    footer = section.footer
    footer.is_linked_to_previous = False
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("CTRLNET 控制网报告    ")
    _apply_run_font(run, size=Pt(8))
    _add_field(p, " PAGE ")
    run = p.add_run(" / ")
    _apply_run_font(run, size=Pt(8))
    _add_field(p, " NUMPAGES ")


def _add_field(paragraph: Paragraph, instr: str) -> None:
    run = paragraph.add_run()
    _apply_run_font(run, size=Pt(8))
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    text = OxmlElement("w:instrText")
    text.set(qn("xml:space"), "preserve")
    text.text = instr
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(text)
    run._r.append(end)


# ----- cover & contents -------------------------------------------------------

def _add_cover(doc: Document, data: Mapping[str, Any]) -> None:
    brand = doc.add_paragraph()
    brand.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = brand.add_run("CTRLNET · 控制网平差与设计")
    _apply_run_font(run, size=Pt(11), italic=True)
    title = doc.add_paragraph(style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = title.add_run(str(data.get("title") or "控制网报告"))
    _apply_run_font(run, size=Pt(22), bold=True)
    kind = "设计（先验精度）+ 实测平差" if data.get("measured") else "设计（先验精度）"
    sub = doc.add_paragraph()
    run = sub.add_run(kind + "报告")
    _apply_run_font(run, size=Pt(12), italic=True)
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for key, value in cover_rows(data):
        row = table.add_row().cells
        row[0].text = key
        row[1].text = value
        for cell, bold in zip(row, (True, False)):
            for p in cell.paragraphs:
                for run in p.runs:
                    _apply_run_font(run, size=Pt(10), bold=bold)
    _shade_header_row(table, first_column=True)
    note = doc.add_paragraph()
    note.paragraph_format.space_before = Pt(12)
    run = note.add_run("本报告由 ctrlnet 根据工程快照自动生成；设计精度为先验估计，实测章节基于存储的观测值，施工与成果使用前请复核。")
    _apply_run_font(run, size=Pt(9), italic=True)
    doc.add_page_break()


def _body_markdown(markdown: str) -> str:
    lines = markdown.splitlines()
    i = 0
    if lines and lines[0].startswith("# "):
        i = 1
    while i < len(lines) and (lines[i].startswith(">") or not lines[i].strip()):
        i += 1
    return "\n".join(lines[i:])


def _section_heads(body: str) -> List[Tuple[str, str]]:
    heads: List[Tuple[str, str]] = []
    for line in body.splitlines():
        m = _H2.match(line.strip())
        if m:
            heads.append((f"sec-{m.group(1)}", f"{m.group(1)}. {m.group(2)}"))
    return heads


def _enable_update_fields(doc: Document) -> None:
    """Ask Word to refresh fields (TOC / PAGEREF / PAGE) when the file is opened."""
    settings = doc.settings.element
    upd = settings.find(qn("w:updateFields"))
    if upd is None:
        upd = OxmlElement("w:updateFields")
        settings.append(upd)
    upd.set(qn("w:val"), "true")


def _set_outline_level(paragraph: Paragraph, level: int) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    el = pPr.find(qn("w:outlineLvl"))
    if el is None:
        el = OxmlElement("w:outlineLvl")
        pPr.append(el)
    el.set(qn("w:val"), str(int(level)))


def _append_fld_char(run, kind: str) -> None:
    el = OxmlElement("w:fldChar")
    el.set(qn("w:fldCharType"), kind)
    run._r.append(el)


def _append_instr(run, text: str) -> None:
    el = OxmlElement("w:instrText")
    el.set(qn("xml:space"), "preserve")
    el.text = text
    run._r.append(el)


def _add_pageref(paragraph: Paragraph, anchor: str) -> None:
    run = paragraph.add_run()
    _apply_run_font(run, size=Pt(11))
    _append_fld_char(run, "begin")
    _append_instr(run, rf" PAGEREF {anchor} \h ")
    _append_fld_char(run, "separate")
    # cached result; Word / LibreOffice replace this when fields are updated
    t = OxmlElement("w:t")
    t.text = "?"
    run._r.append(t)
    _append_fld_char(run, "end")


def _add_contents(doc: Document, heads: Sequence[Tuple[str, str]]) -> None:
    """Word TOC field, with the existing bookmark list (plus PAGEREF) as the cached / fallback result."""
    title = doc.add_paragraph("目录", style="Heading 1")
    _set_outline_level(title, 9)  # do not include this heading in the TOC field
    _bookmark(title, "toc")
    note = doc.add_paragraph()
    note.paragraph_format.space_after = Pt(8)
    run = note.add_run("在 Word 中打开时会更新页码。若页码未出现，请右键目录并选择「更新域」。书签列表作为后备保留。")
    _apply_run_font(run, size=Pt(9), italic=True)

    begin = doc.add_paragraph()
    br = begin.add_run()
    _apply_run_font(br, size=Pt(11))
    _append_fld_char(br, "begin")
    _append_instr(br, r' TOC \o "2-2" \h \z \u ')
    _append_fld_char(br, "separate")

    if not heads:
        empty = doc.add_paragraph("（本节根据报告正文的二级标题自动生成）")
        _apply_run_font(empty.add_run("") if False else empty.runs[0] if empty.runs else empty.add_run(), size=Pt(11))
    for anchor, heading in heads:
        item = doc.add_paragraph()
        item.paragraph_format.space_after = Pt(2)
        tabs = OxmlElement("w:tabs")
        tab = OxmlElement("w:tab")
        tab.set(qn("w:val"), "right")
        tab.set(qn("w:leader"), "dot")
        tab.set(qn("w:pos"), "9072")  # ~16 cm from the left margin (A4 with 2 cm margins)
        tabs.append(tab)
        item._p.get_or_add_pPr().append(tabs)
        _add_hyperlink(item, anchor, heading)
        pad = item.add_run("	")
        _apply_run_font(pad, size=Pt(11))
        _add_pageref(item, anchor)

    end = doc.add_paragraph()
    er = end.add_run()
    _append_fld_char(er, "end")
    doc.add_page_break()


def toc_field_instruction(path: Path | str) -> str:
    """Concatenated w:instrText values of the document (for tests)."""
    from docx import Document as _D
    doc = _D(str(path))
    texts: List[str] = []
    for el in doc.element.iter(qn("w:instrText")):
        if el.text:
            texts.append(el.text)
    return " ".join(texts)


_bookmark_seq = 0


def _bookmark(paragraph: Paragraph, name: str) -> None:
    global _bookmark_seq
    _bookmark_seq += 1
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(_bookmark_seq))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(_bookmark_seq))
    paragraph._p.insert(0, start)
    paragraph._p.append(end)


def _add_hyperlink(paragraph: Paragraph, anchor: str, text: str) -> None:
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("w:anchor"), anchor)
    run = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rPr.append(color)
    rPr.append(u)
    _set_rpr_fonts(rPr)
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), "22")
    rPr.append(size)
    run.append(rPr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    run.append(t)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


# ----- markdown body ----------------------------------------------------------

def _render_markdown(doc: Document, markdown: str, out_dir: Path) -> None:
    lines = markdown.splitlines()
    i, n = 0, len(lines)
    in_code = False
    code: List[str] = []
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                _add_code(doc, "\n".join(code))
                code, in_code = [], False
            else:
                in_code = True
            i += 1
            continue
        if in_code:
            code.append(line)
            i += 1
            continue
        if _is_table_row(stripped) and i + 1 < n and _is_table_sep(lines[i + 1].strip()):
            rows = [stripped]
            i += 1
            while i < n and _is_table_row(lines[i].strip()):
                rows.append(lines[i].strip())
                i += 1
            _add_table(doc, rows)
            continue
        if stripped.startswith("!["):
            _add_image(doc, stripped, out_dir)
            i += 1
            continue
        if stripped.startswith(">"):
            quote: List[str] = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            _add_quote(doc, " ".join(quote))
            continue
        if stripped.startswith("#"):
            _add_heading(doc, stripped)
            i += 1
            continue
        if re.match(r"^[-*+] ", stripped):
            items: List[str] = []
            while i < n and re.match(r"^[-*+] ", lines[i].strip()):
                items.append(re.sub(r"^[-*+] ", "", lines[i].strip()))
                i += 1
            for item in items:
                p = doc.add_paragraph(style="List Bullet")
                _add_inline(p, item)
            continue
        if not stripped:
            i += 1
            continue
        p = doc.add_paragraph()
        _add_inline(p, stripped)
        i += 1


def _is_table_row(line: str) -> bool:
    return line.startswith("|") and line.endswith("|") and len(line) > 1


def _is_table_sep(line: str) -> bool:
    if not _is_table_row(line):
        return False
    cells = [c.strip() for c in line.strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", c.replace(" ", "")) for c in cells)


def _split_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) >= 0x2E80 else 1 for ch in text)


def _column_aligns(sep_line: str, cols: int) -> List[str]:
    cells = _split_row(sep_line)
    out = ["right" if c.replace(" ", "").endswith(":") and not c.replace(" ", "").startswith(":") else "left" for c in cells]
    return (out + ["left"] * cols)[:cols]


def _column_widths(header: Sequence[str], body_rows: Sequence[Sequence[str]], cols: int, total: int) -> List[int]:
    """Column widths (twips) sized to the content: short numeric columns never wrap, long text columns share the rest."""
    char, pad = 92, 216  # one 8-pt ASCII character ≈ 92 twips; 0.19 cm cell margins on both sides
    need = []
    for j in range(cols):
        cells = [header[j] if j < len(header) else ""] + [r[j] if j < len(r) else "" for r in body_rows]
        need.append(min(max((_display_width(c) for c in cells), default=1), 40) * char + pad)
    if sum(need) <= total:
        extra = total - sum(need)
        return [int(n + extra * n / sum(need)) for n in need]
    return [int(n * total / sum(need)) for n in need]


def _add_table(doc: Document, rows: Sequence[str]) -> None:
    if len(rows) < 2:
        return
    header = _split_row(rows[0])
    has_sep = _is_table_sep(rows[1])
    body_rows = [_split_row(r) for r in rows[2:]] if has_sep else [_split_row(r) for r in rows[1:]]
    cols = max(len(header), max((len(r) for r in body_rows), default=0))
    aligns = _column_aligns(rows[1], cols) if has_sep else ["left"] * cols
    table = doc.add_table(rows=1 + len(body_rows), cols=cols)
    table.style = "Table Grid"
    table.autofit = False
    for j in range(cols):
        _set_cell(table.rows[0].cells[j], header[j] if j < len(header) else "", bold=True, align=aligns[j],
                  size=7 if cols > 9 else 8)
    for i, row in enumerate(body_rows, start=1):
        for j in range(cols):
            _set_cell(table.rows[i].cells[j], row[j] if j < len(row) else "", align=aligns[j],
                      size=7 if cols > 9 else 8)
    _shade_header_row(table)
    _set_table_width(table)
    for k, row in enumerate(table.rows):  # a table split over pages repeats its header; rows do not split
        trPr = row._tr.get_or_add_trPr()
        if k == 0:
            trPr.append(OxmlElement("w:tblHeader"))
        trPr.append(OxmlElement("w:cantSplit"))
    widths = _column_widths(header, body_rows, cols, int(17 * 567))
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    table._tbl.tblPr.append(layout)
    for j, grid in enumerate(table._tbl.tblGrid.findall(qn("w:gridCol"))):
        grid.set(qn("w:w"), str(widths[j]))
    for row in table.rows:
        for j, cell in enumerate(row.cells):
            cell.width = Twips(widths[j])


def _set_cell(cell, text: str, *, bold: bool = False, align: str = "left", size: int = 8) -> None:
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.space_before = Pt(0)
    if align == "right":
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _add_inline(p, text, size=Pt(size), force_bold=bold)


def _shade_header_row(table: Table, *, first_column: bool = False) -> None:
    target = table.columns[0].cells if first_column else table.rows[0].cells
    for cell in target:
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:fill"), "E8EEF6")
        shd.set(qn("w:val"), "clear")
        tcPr.append(shd)


def _set_table_width(table: Table) -> None:
    tbl = table._tbl
    tblPr = tbl.tblPr
    if tblPr is None:
        tblPr = OxmlElement("w:tblPr")
        tbl.insert(0, tblPr)
    width = OxmlElement("w:tblW")
    width.set(qn("w:type"), "dxa")
    width.set(qn("w:w"), str(int(17 * 567)))  # ~17 cm between 2 cm margins
    existing = tblPr.find(qn("w:tblW"))
    if existing is not None:
        tblPr.remove(existing)
    tblPr.append(width)


def _add_heading(doc: Document, line: str) -> None:
    text = line.lstrip("#").strip()
    hashes = min(len(line) - len(line.lstrip("#")), 4)
    level = max(hashes - 1, 1)  # ## 1. … is Heading 1 (the # title stayed on the cover)
    p = doc.add_heading(text, level=level)
    for run in p.runs:
        _apply_run_font(run, bold=True)
    m = re.match(r"^(\d+)(?:\.(\d+))?\. ", text)
    if m and level == 1:
        _bookmark(p, f"sec-{m.group(1)}" + (f"-{m.group(2)}" if m.group(2) else ""))
    elif m:
        _bookmark(p, f"sec-{m.group(1)}" + (f"-{m.group(2)}" if m.group(2) else ""))


def _add_image(doc: Document, line: str, out_dir: Path) -> None:
    m = re.match(r"!\[([^\]]*)\]\(([^)]+)\)", line.strip())
    if not m:
        return
    caption, src = m.group(1), m.group(2)
    path = Path(src)
    if not path.is_absolute():
        path = out_dir / src
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if path.exists() and path.suffix.lower() == ".svg":
        png = _svg_to_png(path)  # Word cannot embed SVG through python-docx: rasterise next to the SVG
        if png is not None:
            path = png
        else:
            _add_inline(p, f"[矢量图 {src} 未嵌入 DOCX（需要 Chrome/Chromium 栅格化）；见同目录的 SVG、HTML 或 PDF]")
            path = None
    if path is not None and path.exists():
        run = p.add_run()
        try:
            run.add_picture(str(path), width=Cm(15.5))
        except Exception:
            _add_inline(p, f"[无法插入图片：{src}]")
    else:
        _add_inline(p, f"[缺图：{src}]")
    if caption:
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = cap.add_run(f"图：{caption}")
        _apply_run_font(run, size=Pt(9), italic=True)


def _svg_to_png(svg: Path, scale: float = 2.0) -> Optional[Path]:
    """Rasterise an SVG with headless Chrome/Chromium (the browser the PDF export already uses); ``None`` if impossible."""
    from .pdfreport import find_chrome
    png = svg.with_suffix(".png")
    if png.exists() and png.stat().st_mtime >= svg.stat().st_mtime:
        return png
    text = svg.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'<svg[^>]*\bwidth="([\d.]+)(?:px)?"[^>]*\bheight="([\d.]+)(?:px)?"', text)
    if not m:
        return None
    w, h = int(float(m.group(1))), int(float(m.group(2)))
    try:
        from playwright.sync_api import sync_playwright  # optional ([e2e] extra), same engine as the PDF export
        chrome = find_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=chrome) if chrome else pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
                page.goto(svg.as_uri())
                page.screenshot(path=str(png), clip={"x": 0, "y": 0, "width": w, "height": h})
            finally:
                browser.close()
    except Exception:  # noqa: BLE001 - the figure is optional
        return None
    return png if png.is_file() and png.stat().st_size > 0 else None


def _add_quote(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.5)
    _add_inline(p, text, italic=True, size=Pt(10))


def _add_code(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.4)
    run = p.add_run(text)
    _apply_run_font(run, size=Pt(9), name="Noto Sans Mono CJK SC")
    # if that mono face is missing, Calibri still shows ASCII commands
    run.font.name = "Consolas"
    rPr = run._element.get_or_add_rPr()
    _set_rpr_fonts(rPr)
    rFonts = rPr.find(qn("w:rFonts"))
    rFonts.set(qn("w:ascii"), "Consolas")
    rFonts.set(qn("w:hAnsi"), "Consolas")


def _add_inline(paragraph: Paragraph, text: str, *, size: Optional[Pt] = None,
                italic: bool = False, force_bold: bool = False) -> None:
    if not text:
        return
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            run = paragraph.add_run(text[pos:m.start()])
            _apply_run_font(run, size=size, italic=italic, bold=force_bold or None)
        token = m.group(0)
        if token.startswith("**"):
            run = paragraph.add_run(token[2:-2])
            _apply_run_font(run, size=size, italic=italic, bold=True)
        elif token.startswith("`"):
            run = paragraph.add_run(token[1:-1])
            _apply_run_font(run, size=size or Pt(10), name="Consolas", italic=italic, bold=force_bold or None)
        else:
            run = paragraph.add_run(token[1:-1])
            _apply_run_font(run, size=size, italic=True, bold=force_bold or None)
        pos = m.end()
    if pos < len(text):
        run = paragraph.add_run(text[pos:])
        _apply_run_font(run, size=size, italic=italic, bold=force_bold or None)


def _iter_blocks(doc: Document) -> Iterable:
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


__all__ = ["write_docx", "document_text", "heading_texts", "image_count", "find_soffice", "docx_to_pdf"]
