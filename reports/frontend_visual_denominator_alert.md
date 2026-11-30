# Denominator failure emphasis

Candidate: `denominator_alert_1796026391630717884`.

The thesis denominator table previously indicated failing values with red text alone. Failing denominator cells now have a pale red background and a 3px inset marker. The treatment persists over alternating row backgrounds and hover. Existing numeric values, comparison operators, passing cells, row sizes and scrolling remain unchanged. This CSS change is limited to `#denom-table td.denom-fail`.

Chromium evidence uses the real example 1 calculation at 1440×900, 390×844 and 740×360. The suggested-grade calculation checks Qxx 0.6502 and 17 passing rows; selecting 三等 produces 17 failing denominators with the existing `< 1/80000` comparisons. Before captures pin CSS to baseline `6180876`; after captures use the working source. Table and context screenshots are matched at each viewport, after the temporary toast clears. The focused script checks failure fill/marker, hover persistence, passing-cell absence of marker, keyboard scrolling and viewport containment. It does not claim a mixed-status fixture or broad browser coverage.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_denominator_alert_1796026391630717884/` (`before/`, `after/`, `independent/`, `independent_review.md`, `pytest.txt`, `dashboard.txt`, `thesis.txt`). Initial review failed on an immediate keyboard-scroll assertion and incomplete after evidence; the harness now waits for browser scrolling, and final evidence is regenerated for re-review.

Dashboard regression covers five widths and layer/scenario/profile interactions. The thesis regression checks example calculation, result values and 17 denominator rows. Independent source review and a fresh focused rerun PASS; the initial harness failure is preserved and resolved in the review evidence. Full pytest PASS: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 183.20s. Scope is this sample and Chromium; existing acceptance and remaining product gaps are unchanged.
