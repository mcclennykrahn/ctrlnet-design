"""PDF design report: a print layout of the HTML report (cover, contents, A4 print CSS) rendered by Chromium.

Renderer order: Playwright (if installed; page header/footer with page numbers) driving the Chromium found by
:func:`find_chrome` or Playwright's bundled browser; otherwise the Chrome/Chromium command line
(``--headless --print-to-pdf``, footer without page numbers). Chrome is located via ``CTRLNET_CHROME`` or the
usual install paths. Without either a :class:`RuntimeError` explains how to enable PDF output
(the web API answers 503).

Contents page numbers: the contents entries link to the section headings, so Chromium writes a PDF named
destination per section. :func:`write_pdf` renders once with blank fixed-width number cells, reads the
destination pages (pypdf, the ``pdf`` extra), and renders again with the numbers. The cells have the same size,
so the pagination does not move; the second PDF's destinations are checked against the numbers it prints.
Without pypdf, or if the check fails, the contents are links without numbers, never wrong numbers.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import __version__

CHROME_CANDIDATES = ("/opt/ungoogled-chromium/chrome", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                     "/usr/bin/chromium", "/usr/bin/chromium-browser",
                     "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                     r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                     r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge")

PRINT_CSS = """
@page { size: A4; margin: 20mm 15mm 18mm 15mm; }
html, body { background:#fff !important; }
body { font-size: 10pt; line-height: 1.55; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
main { max-width:none !important; margin:0 !important; padding:0 !important; border:0 !important;
  box-shadow:none !important; border-radius:0 !important; }
h1, h2, h3 { break-after: avoid; page-break-after: avoid; }
h2 { font-size: 14.5pt; margin-top: 22px; }
h3 { font-size: 11.5pt; }
table { font-size: 8.4pt; break-inside: auto; }
thead { display: table-header-group; }
tr, img, blockquote, pre { break-inside: avoid; page-break-inside: avoid; }
img { max-height: 225mm; width: auto; }
pre { white-space: pre-wrap; }
a { color: inherit; text-decoration: none; }
.footer { display: none; }
.cover { height: 247mm; display: flex; flex-direction: column; break-after: page; page-break-after: always; }
.cover .brand { font-size: 10pt; letter-spacing: 3px; color: #1d4ed8; font-weight: 700; margin-top: 40mm; }
.cover h1 { font-size: 24pt; line-height: 1.3; margin: 8mm 0 4mm; border: 0; }
.cover .sub { font-size: 12pt; color: #475569; margin-bottom: 18mm; }
.cover table { font-size: 10pt; width: 100%; margin-top: auto; }
.cover th { width: 32%; }
.cover .note { font-size: 8.5pt; color: #64748b; margin-top: 6mm; }
.toc { break-after: page; page-break-after: always; }
.toc h2 { border: 0; }
.toc ol { list-style: none; padding-left: 0; font-size: 11pt; }
.toc li { border-bottom: 1px dotted #cbd5e1; padding: 5px 0; margin: 0; }
.toc li a { display: flex; justify-content: space-between; gap: 8mm; }
.toc .pg { flex: 0 0 12mm; text-align: right; font-variant-numeric: tabular-nums; }
"""
_H2 = re.compile(r"<h2>(.*?)</h2>", re.S)


def find_chrome() -> Optional[str]:
    """Chromium/Chrome/Edge executable: ``CTRLNET_CHROME``, known paths, then ``PATH``; ``None`` if absent."""
    value = os.environ.get("CTRLNET_CHROME")
    if value:
        if not Path(value).exists():
            raise RuntimeError(f"CTRLNET_CHROME={value} 不存在")
        return value
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    for name in CHROME_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def cover_rows(data: Mapping[str, Any]) -> List[Tuple[str, str]]:
    project = data.get("project") or {}
    scenario = data.get("scenario") or {}
    summary = (data.get("selected") or {}).get("summary") or {}
    rows = [("工程", f"{project.get('name')}（{project.get('id')}）"),
            ("方案", f"{scenario.get('name')}（{scenario.get('id')}，v{scenario.get('version')}）"),
            ("坐标系", str(project.get("crs") or "未指定")),
            ("网型", str(summary.get("network_kind") or "planar")),
            ("点 / 观测", f"{summary.get('n_points') or len(data.get('point_rows') or []) or '—'} / "
                        f"{len(data.get('observation_rows') or []) or summary.get('n_observations', '—')}"),
            ("输入快照", str((data.get("snapshot") or {}).get("input_hash") or "—")),
            ("软件", f"ctrlnet {__version__}"),
            ("生成时间", str(data.get("generated_at") or ""))]
    return rows


def _number_sections(html_text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Give every body ``<h2>`` an id ``sec-k``; returns the new HTML and [(id, plain title)]."""
    heads: List[Tuple[str, str]] = []

    def sub(m: "re.Match[str]") -> str:
        sid = f"sec-{len(heads) + 1}"
        heads.append((sid, html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()))
        return f'<h2 id="{sid}">{m.group(1)}</h2>'

    return _H2.sub(sub, html_text), heads


def render_print_html(data: Mapping[str, Any], markdown: str, html_text: str,
                      page_numbers: Optional[Mapping[str, int]] = None) -> str:
    """Print layout of the report HTML: cover page + contents + body with A4 print CSS.

    Contents entries link to the section headings (ids ``sec-k``); ``page_numbers`` (id -> page, 1 = cover)
    fills their number cells, which are blank otherwise."""
    title = html.escape(str(data.get("title") or "控制网报告"))
    kind = "设计（先验精度）+ 实测平差" if data.get("measured") else "设计（先验精度）"
    cover = ['<section class="cover">', '<div class="brand">CTRLNET · 控制网平差与设计</div>',
             f"<h1>{title}</h1>", f'<div class="sub">{html.escape(kind)}报告</div>', "<table><tbody>"]
    cover += [f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in cover_rows(data)]
    cover += ["</tbody></table>",
              '<div class="note">本报告由 ctrlnet 根据工程快照自动生成；设计精度为先验估计，'
              "实测章节基于存储的观测值，施工与成果使用前请复核。</div>", "</section>"]
    body, heads = _number_sections(html_text)
    pages = page_numbers or {}
    toc = ['<section class="toc"><h2>目录</h2><ol>'] + [
        f'<li><a href="#{sid}"><span class="t">{html.escape(title)}</span>'
        f'<span class="pg">{pages[sid] if sid in pages else ""}</span></a></li>' for sid, title in heads] + [
        "</ol></section>"]
    out = body.replace("</style>", PRINT_CSS + "</style>", 1)
    return out.replace("<main>\n", "<main>\n" + "\n".join(cover + toc) + "\n", 1)


def section_pages(pdf_path: Path | str) -> Optional[Dict[str, int]]:
    """Page (1 = first page) of every ``sec-k`` named destination in a rendered PDF; ``None`` without pypdf."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    out: Dict[str, int] = {}
    try:
        reader = PdfReader(str(pdf_path))
        for name, dest in reader.named_destinations.items():
            key = str(name).lstrip("/")
            if key.startswith("sec-"):
                page = reader.get_destination_page_number(dest)
                if page is not None and page >= 0:
                    out[key] = page + 1
    except Exception:  # unreadable / unexpected PDF structure: no numbers rather than a failed report
        return None
    return out


def _footer_text(data: Mapping[str, Any]) -> str:
    project = (data.get("project") or {}).get("name") or ""
    scenario = (data.get("scenario") or {}).get("name") or ""
    return f"CTRLNET · {project} · {scenario}"


def html_to_pdf(print_html: str, out_path: Path | str, *, footer: str = "CTRLNET",
                timeout_s: float = 120.0) -> Tuple[Path, str]:
    """Render ``print_html`` to ``out_path``; returns ``(path, renderer)`` (``playwright`` or ``chrome-cli``)."""
    out = Path(out_path)
    chrome = find_chrome()
    try:
        from playwright.sync_api import sync_playwright  # optional dependency ([e2e] extra)
    except ImportError:
        sync_playwright = None
    errors = []
    if sync_playwright is not None:
        try:
            esc = html.escape(footer)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=chrome) if chrome else pw.chromium.launch()
                try:
                    page = browser.new_page()
                    page.set_content(print_html, wait_until="load", timeout=timeout_s * 1000)
                    page.emulate_media(media="print")
                    page.pdf(path=str(out), format="A4", print_background=True, prefer_css_page_size=True,
                             display_header_footer=True,
                             header_template="<span></span>",
                             footer_template=(
                                 '<div style="font-size:7.5pt;color:#64748b;width:100%;padding:0 15mm;'
                                 'display:flex;justify-content:space-between;font-family:sans-serif">'
                                 f"<span>{esc}</span><span>第 <span class=\"pageNumber\"></span> / "
                                 '<span class="totalPages"></span> 页</span></div>'))
                finally:
                    browser.close()
            if out.is_file() and out.stat().st_size > 0:
                return out, "playwright"
        except Exception as exc:  # fall back to the command line
            errors.append(f"playwright: {exc}")
    if chrome:
        with tempfile.TemporaryDirectory(prefix="ctrlnet-pdf-") as tmp:
            src = Path(tmp) / "report.html"
            src.write_text(print_html, encoding="utf-8")
            cmd = [chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                   f"--user-data-dir={Path(tmp) / 'profile'}", f"--print-to-pdf={out}", src.as_uri()]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                cmd.insert(1, "--no-sandbox")
            done = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s)
            if out.is_file() and out.stat().st_size > 0:
                return out, "chrome-cli"
            errors.append(f"chrome: exit {done.returncode} {done.stderr.decode('utf-8', 'replace')[-300:]}")
    detail = "；".join(errors) if errors else "未找到 Chrome/Chromium/Edge"
    raise RuntimeError("无法生成 PDF：" + detail + "。请安装 Chrome/Chromium 或设置 CTRLNET_CHROME，"
                       "或 pip install playwright && python -m playwright install chromium")


def write_pdf(data: Mapping[str, Any], out_path: Path | str) -> Tuple[Path, str]:
    """PDF of a :func:`ctrlnet.reportgen.build_report` result (needs ``markdown`` and ``html``), with contents
    page numbers when pypdf is installed (two passes, see the module docstring)."""
    footer = _footer_text(data)
    blank = render_print_html(data, data["markdown"], data["html"])
    path, renderer = html_to_pdf(blank, out_path, footer=footer)
    pages = section_pages(path)
    n_sections = len(_number_sections(data["html"])[1])
    if not pages or len(pages) != n_sections:  # no pypdf / destinations missing: links without numbers
        return path, renderer
    for _ in range(2):  # numbers do not change the layout; a second round only guards against surprises
        path, renderer = html_to_pdf(render_print_html(data, data["markdown"], data["html"], pages), out_path,
                                     footer=footer)
        again = section_pages(path)
        if again == pages:
            return path, renderer + "+toc"
        if not again or len(again) != n_sections:
            break
        pages = again
    return html_to_pdf(blank, out_path, footer=footer)  # not converged: never print wrong numbers


__all__: Sequence[str] = ("find_chrome", "render_print_html", "html_to_pdf", "write_pdf", "cover_rows", "section_pages")
