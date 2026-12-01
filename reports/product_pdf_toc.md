# product_pdf_toc — PDF contents with page numbers (and clickable entries)

## What
- `ctrlnet.pdfreport`: body `<h2>` get ids `sec-k`; contents entries are links (`<a href="#sec-k">`) with a
  fixed-width number cell.
- Chromium writes a PDF named destination per linked section. `write_pdf` works in passes:
  1. Render with blank cells.
  2. Read the destination pages (`section_pages`, pypdf).
  3. Render again with the numbers. Same cell size, so the pagination doesn't move.
  4. Accept only if the new PDF's destinations equal the printed numbers (renderer label `…+toc`).
- Missing pypdf, a missing destination, an unreadable PDF or non-converging passes all give contents without
  numbers, never unchecked numbers.
- The contents are built from the HTML headings (no longer re-parsed from Markdown).
- `pypdf>=4` added to the `pdf` extra. README and docs/reference.md updated: reference.md still said "PDF not
  implemented", stale text from the old README.

## Real numbers
- Demo project report:
  - 17 pages, 1,158,991 B, `playwright+toc`, 3.6 s for both passes.
  - 13 sections on pages 3, 3, 6, 6, 6, 6, 7, 10, 10, 10, 12, 14, 16.
  - Checked: every heading is on the stated page (pdftotext per page), and the stated page equals the footer
    "第 n / 17 页" (e.g. §7 on p. 7, §12 on p. 14).
- Browser e2e: hybrid PDF downloaded via the header button, 11 pages. All 13 contents lines end with a page
  number (3, 3, 4, 4, 4, 6, 6, 7, 7, 7, 8, 9, 10), ascending and within the document. The 联合设计精度
  subsection is between the stated §5 and §6 pages.
- pytest 1438 passed, 3 skipped, 2 xfailed (after the review fixes); browser e2e exit 0.

## Review
- Self-review:
  - The loop could print numbers that weren't confirmed if the passes didn't converge. It now re-renders blank.
  - Incomplete destinations no longer waste renders.
  - A pypdf exception no longer fails the report. Stub-renderer test for all four cases.
- Re-review:
  - The docstring paragraph split a sentence (fixed).
  - The e2e upper bound must be ≤ the §6 page: a section can start on the page where the previous one ends.

## Limits
- The Chrome command-line fallback (no Playwright) couldn't be exercised on this box: Chrome 156
  `--headless=new --print-to-pdf` hangs even for a one-line page (also with --no-sandbox and the usual container
  flags; pre-existing, not caused by this change). Whether it writes named destinations is unverified here. If
  it doesn't, its contents simply have no numbers.
- Only `##` sections are listed (no sub-sections).
