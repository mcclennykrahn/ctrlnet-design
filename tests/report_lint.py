"""Structural lint of generated reports (Markdown / HTML / DOCX): used by tests and ``scripts/audit_reports.py``."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List

BAD_TOKENS = [r"\bnan\b", r"\binf\b", r"\bNone\b", r"\bnull\b", r"\bundefined\b", r"\{\{", r"\}\}", r"Traceback", "\ufffd",
              r"Ã.", r"â€", r"\bNaN\b", r"\bInfinity\b", r"(?<![\d.])-0\.0+(?![\d.])"]


def _split_row(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c for c in re.split(r"(?<!\\)\|", s)]


def lint_markdown(text: str, base_dir: Path | None = None) -> List[str]:
    """Return a list of problems (empty = clean)."""
    problems: List[str] = []
    lines = text.split("\n")
    in_code = False
    i = 0
    h2_seen: List[int] = []
    sub_seen: Dict[int, List[int]] = {}
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue
        if ln.startswith("|"):
            j = i
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            block = lines[i:j]
            if i > 0 and lines[i - 1].strip() != "":
                problems.append(f"line {i + 1}: no blank line before table")
            if j < len(lines) and lines[j].strip() != "":
                problems.append(f"line {j + 1}: no blank line after table (next: {lines[j][:40]!r})")
            if len(block) < 2 or not all(re.fullmatch(r"\s*:?-{3,}:?\s*", c) for c in _split_row(block[1])):
                problems.append(f"line {i + 1}: table without separator row")
            else:
                n = len(_split_row(block[0]))
                for k, row in enumerate(block):
                    c = len(_split_row(row))
                    if c != n:
                        problems.append(f"line {i + 1 + k}: table row has {c} cells, header has {n}")
                if len(block) == 2:
                    problems.append(f"line {i + 1}: table has a header but no rows")
            i = j
            continue
        m = re.match(r"^(#{1,6}) (.*)$", ln)
        if m:
            if i > 0 and lines[i - 1].strip() != "":
                problems.append(f"line {i + 1}: heading without blank line before: {ln[:50]!r}")
            if i + 1 < len(lines) and lines[i + 1].strip() != "":
                problems.append(f"line {i + 1}: heading without blank line after: {ln[:50]!r}")
            level, title = len(m.group(1)), m.group(2)
            nm = re.match(r"^(\d+)\. ", title)
            if level == 2 and nm:
                h2_seen.append(int(nm.group(1)))
            sm = re.match(r"^(\d+)\.(\d+) ", title)
            if level == 3 and sm:
                sub_seen.setdefault(int(sm.group(1)), []).append(int(sm.group(2)))
        i += 1
    if in_code:
        problems.append("unbalanced code fence")
    if h2_seen != sorted(h2_seen) or len(set(h2_seen)) != len(h2_seen):
        problems.append(f"section numbers not strictly increasing: {h2_seen}")
    for sec, subs in sub_seen.items():
        if subs != list(range(1, len(subs) + 1)) and subs != sorted(set(subs)):
            problems.append(f"subsections of {sec} not sequential: {subs}")
    # tokens outside code fences
    stripped = re.sub(r"```.*?```", "", text, flags=re.S)
    for pat in BAD_TOKENS:
        for m in re.finditer(pat, stripped):
            ctx = stripped[max(0, m.start() - 30): m.end() + 30].replace("\n", " ")
            problems.append(f"suspicious token {pat!r}: …{ctx}…")
            break
    if base_dir is not None:
        for m in re.finditer(r"!\[[^\]]*\]\(([^)]+)\)", text):
            if not (Path(base_dir) / m.group(1)).exists():
                problems.append(f"missing image {m.group(1)}")
    return problems


class _H(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = 0
        self.thead = 0
        self.imgs: List[str] = []
        self.headings: List[str] = []
        self._h = None
        self.charset = False
        self.title = ""
        self._t = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.tables += 1
        if tag == "thead":
            self.thead += 1
        if tag == "img":
            self.imgs.append(a.get("src", ""))
        if tag in ("h1", "h2", "h3", "h4"):
            self._h = tag
            self.headings.append("")
        if tag == "meta" and "charset" in a:
            self.charset = True
        if tag == "title":
            self._t = True

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "h4"):
            self._h = None
        if tag == "title":
            self._t = False

    def handle_data(self, data):
        if self._h:
            self.headings[-1] += data
        if self._t:
            self.title += data


def lint_html(text: str, base_dir: Path | None = None) -> List[str]:
    p = _H()
    p.feed(text)
    problems = []
    if not p.charset:
        problems.append("html: no meta charset")
    if not p.title.strip():
        problems.append("html: empty <title>")
    if p.tables and p.thead < p.tables:
        problems.append(f"html: {p.tables} tables but {p.thead} thead")
    for src in p.imgs:
        if src.startswith("data:") or src.startswith("http"):
            continue
        if base_dir is not None and not (Path(base_dir) / src).exists():
            problems.append(f"html: missing image {src}")
    body = re.sub(r"<(script|style|code|pre)[^>]*>.*?</\1>", "", text, flags=re.S)
    visible = re.sub(r"<[^>]+>", " ", body)
    for pat in BAD_TOKENS[:-1]:
        m = re.search(pat, visible)
        if m:
            problems.append(f"html: suspicious token {pat!r}: …{visible[max(0, m.start() - 30): m.end() + 30]!r}…")
    return problems


def docx_summary(path: Path) -> Dict[str, object]:
    import docx
    d = docx.Document(str(path))
    heads = [p.text for p in d.paragraphs if p.style.name.lower().startswith("heading")]
    return {"paragraphs": len(d.paragraphs), "tables": len(d.tables), "headings": heads,
            "images": len(d.inline_shapes), "table_rows": [len(t.rows) for t in d.tables]}
