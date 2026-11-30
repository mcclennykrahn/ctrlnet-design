# Denominator result text readability

Candidate: `result_type_1796027637470044852`.

Increased denominator-table text from 12px to 13px to make edge lengths, computed denominators and tolerance comparisons easier to read. Existing padding, sticky identifiers, sticky header divider, failure emphasis and bounded scrolling remain in use. Larger text reduces the number of visible rows slightly and can increase horizontal scrolling in narrow panels.

Matched Chromium before/after captures cover 1440×900, 390×844 and 740×360 using actual sample calculations with passing and failing tolerances. Focused checks verify font size, unchanged sample Qxx and row count, failure styling, keyboard scrolling and absence of document overflow. Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_result_type_1796027637470044852`.

Independent review found an inherited keyboard assertion that started from an already scrolled table. The final harness resets to the top before testing End. Independent re-review, focused rerun, dashboard and thesis calculation regressions and full pytest results are recorded in the delivery artifacts. Evidence is limited to Chromium and the supplied sample; existing product acceptance and remaining gaps are unchanged. Unrelated sample database dirt and docs/target deletions are excluded.
