"""PDF design report: a print layout of the HTML report (cover, contents, A4 print CSS) rendered by Chromium.

Renderer order: Playwright (if installed; page header/footer with page numbers) driving the Chromium found by
:func:`find_chrome` or Playwright's bundled browser; otherwise the Chrome/Chromium command line
(``--headless --print-to-pdf``, footer without page numbers). Chrome is located via ``CTRLNET_CHROME`` or the
usual install paths. Without either a :class:`RuntimeError` explains how to enable PDF output
(the web API answers 503, like DOCX without pandoc).
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, List, Mapping, Optional, Sequence, Tuple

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
"""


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


def _headings(markdown: str) -> List[str]:
    out = []
    in_code = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and line.startswith("## "):
            out.append(re.sub(r"[*`]", "", line[3:]).strip())
    return out


def cover_rows(data: Mapping[str, Any]) -> List[Tuple[str, str]]:
    project = data.get("project") or {}
    scenario = data.get("scenario") or {}
    summary = (data.get("selected") or {}).get("summary") or {}
    rows = [("工程", f"{project.get('name')}（{project.get('id')}）"),
            ("方案", f"{scenario.get('name')}（{scenario.get('id')}，v{scenario.get('version')}）"),
            ("坐标系", str(project.get("crs") or "未指定")),
            ("网型", str(summary.get("network_kind") or "planar")),
            ("点 / 观测", f"{summary.get('n_points', '—')} / {summary.get('n_observations', '—')}"),
            ("输入快照", str((data.get("snapshot") or {}).get("input_hash") or "—")),
            ("软件", f"ctrlnet {__version__}"),
            ("生成时间", str(data.get("generated_at") or ""))]
    return rows


def render_print_html(data: Mapping[str, Any], markdown: str, html_text: str) -> str:
    """Print layout of the report HTML: cover page + contents + body with A4 print CSS."""
    title = html.escape(str(data.get("title") or "控制网报告"))
    kind = "设计（先验精度）+ 实测平差" if data.get("measured") else "设计（先验精度）"
    cover = ['<section class="cover">', '<div class="brand">CTRLNET · 控制网平差与设计</div>',
             f"<h1>{title}</h1>", f'<div class="sub">{html.escape(kind)}报告</div>', "<table><tbody>"]
    cover += [f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in cover_rows(data)]
    cover += ["</tbody></table>",
              '<div class="note">本报告由 ctrlnet 根据工程快照自动生成；设计精度为先验估计，'
              "实测章节基于存储的观测值，施工与成果使用前请复核。</div>", "</section>"]
    heads = _headings(markdown)
    toc = ['<section class="toc"><h2>目录</h2><ol>'] + [f"<li>{html.escape(h)}</li>" for h in heads] + [
        "</ol></section>"]
    out = html_text.replace("</style>", PRINT_CSS + "</style>", 1)
    return out.replace("<main>\n", "<main>\n" + "\n".join(cover + toc) + "\n", 1)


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
    """PDF of a :func:`ctrlnet.reportgen.build_report` result (needs ``markdown`` and ``html``)."""
    return html_to_pdf(render_print_html(data, data["markdown"], data["html"]), out_path,
                       footer=_footer_text(data))


__all__: Sequence[str] = ("find_chrome", "render_print_html", "html_to_pdf", "write_pdf", "cover_rows")
