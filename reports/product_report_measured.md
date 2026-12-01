# Product slice: measured section in the HTML / DOCX design report

Date: 2026-11-30 (UTC-8). Base: 6d7927c.

## What changed
- `reportgen`: new §12 "实测平差与粗差探测" (statistics, χ² before/after, snooping test and critical
  value, removed observations, robust summary if any; §12.1 adjusted coordinates with shifts and
  a posteriori σ; §12.2 residual table — removed/flagged and largest statistics first when > 40 rows;
  test-statistic bar chart in the figures). Reproducibility moved to §13. Header line adapts.
- `measured` option `auto` (default: included when every enabled observation has a value, otherwise
  the section explains why and points to `ctrlnet import`), `on` (raise), `off`; `--measured-test w|tau`.
  Applies to Markdown, HTML, DOCX (pandoc) and the dashboard report downloads.
- Small σ (< 0.1″) printed with 4 decimals (the Ghilani azimuth σ 0.001″ showed as 0.00″).
- Tests: `tests/test_report_measured.py` (5; DOCX test skips without pandoc); `tests/test_report.py`
  heading list updated.

## Evidence
- Ghilani Example 16.2 project report: §12 shows σ̂0 0.353, variance factor 0.1243, dof 12,
  χ² 28.55/22.36 rejected → 1.49/21.03 passed, QTR removed (w 5.20 at removal); screenshots
  `report-measured-section.png`, `report-measured-figure.png`.
- DOCX built with pandoc 3.9 (throwaway venv binary): document.xml contains §12 and QTR, ≥ 3 images.
- Demo project report: §12 present with the "residuals ≈ 0, design values" warning (σ̂0 0.000).

## Self-review / re-review
- The measured run reuses the cached result (input-hash cache), so report generation does not
  recompute unchanged scenarios; failures in auto mode never break the design report.
- Checked HTML base64 embedding of the new figure and the DOCX image count; checked the truncated
  table keeps removed/flagged rows; checked `--measured on` raises on incomplete data.
- Full pytest 1315 passed, 3 skipped (ezdxf, pyproj, pandoc not installed in the project venv), 2 xfailed.
