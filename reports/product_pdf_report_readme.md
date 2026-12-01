# product_pdf_report_readme — PDF report, report follows measured model, README as product overview

Commit a33bdfa.

- `ctrlnet.pdfreport`: print layout of the HTML report (cover with project / scenario / CRS / network kind /
  counts / snapshot hash / version / time, contents, A4 print CSS with repeated table headers), rendered by
  Playwright + Chrome (footer "project · scenario — 第 N / M 页") or the Chrome CLI; RuntimeError → CLI exit 3 /
  API 503 with instructions. CLI `ctrlnet report --pdf`, API `/api/report?format=pdf`, dashboard PDF button.
- Report §12 follows `--measured-model/--measured-zeta` (API `measured_model/measured_zeta`; dashboard links follow
  the measured panel selects); hybrid §12 = combined solution with 12.n subsections + statistics figure; §13
  reproduce command carries the flags; separate-model failure note suggests hybrid. Titles by network kind.
- README rewritten (99 lines) as a product overview; previous 2227-line README moved verbatim to
  docs/reference.md (10 relative links rebased, 0 broken). examples/hybrid_utm50 quick start, verified by
  tests/test_examples_quickstart.py (numbers quoted in README asserted). `python -m ctrlnet`. pyproject `pdf` extra.

Numbers: demo sample PDF 17 A4 pages, fonts embedded (Inter, Noto Sans CJK SC); hybrid project PDF via the
browser download 886,658 bytes, 9 pages, §12 hybrid (χ² 61.23 → 11.71, L34 removed). pytest 1414 passed,
3 skipped, 2 xfailed (205 s); e2e exit 0 (4 projects, all reports 200).

Review: self-review fixed a test bug (cover h1 matched before body h1), the stale test asserting pdf = 400,
a wrong `/docs` URL (actual `/api/docs`), a README example that implied the hybrid demo works in separate τ/IGG-III
mode, the statistics figure missing for hybrid results, and the §13 reproduce command not carrying the model.
Limits: TOC has no page numbers; Chrome-CLI fallback has no page numbers; no hybrid design pre-analysis.
