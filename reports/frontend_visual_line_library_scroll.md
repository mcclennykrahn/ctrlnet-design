# Bounded line-library scrolling

Candidate: `line_library_scroll_1796009765612536323`.

The thesis line library now has a 24rem scroll limit, a subtle border, sticky
column headings and a layered sticky ID corner. Distance and azimuth headings
align with their numeric values. A named keyboard-focusable region with a visible
focus outline permits arrow-key scrolling. Existing rows, values and delete
actions remain in the native table; no calculation or data mutation logic changes.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_line_library_scroll_1796009765612536323`.
Chromium captures compare the 17-line thesis example at 1440×900, 820×900,
390×844, 320×568 and 740×360. Baseline captures use the CSS from `876c548`;
final paired captures close the engineering disclosure and wait for toasts.
The focused harness checks local scrolling, sticky headings and IDs, keyboard
scrolling and last-action visibility, unchanged row text/count and page overflow.

Validation results are recorded in the stage delivery. Scope is Chromium and the
sample line library, not general table virtualization or a product maturity claim.
Existing acceptance status and topology/CRS/deployment gaps are unchanged.

Final validation: 1,274 passed, 1 skipped, 2 xfailed (8 warnings; 275.85 s).
Focused Chromium checks and dashboard/thesis regressions exited 0. Independent
review PASS, including the corrected evidence dimension keys. The one skip is
missing optional pyproj; the two existing thesis exact-reproduction xfails remain.
