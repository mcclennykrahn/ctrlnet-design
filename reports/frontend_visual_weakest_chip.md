# Weakest-point result chip

Candidate: `weakest_chip_1796051621123366682` (new work).

The weakest-point label now has a white background, muted green border, rounded corners and padding beside the pass/fail badge. This makes the point identifier easier to locate as a distinct result while retaining the existing text, calculation and status colors. Border-box sizing and a zero minimum width allow longer labels to wrap within the result panel; sample screenshots exercise the existing short point identifier.

Matched Chromium screenshots at 1440×900, 390×844 and 740×360, focused passing/failing calculations and interaction checks, full pytest, dashboard/editor regression and independent review are recorded under `/workspace/ctrlnet-v08/cn_frontend_visual_weakest_chip_1796051621123366682/`.

Coverage is limited to Chromium and the sample networks; this is a visual change and does not alter acceptance or remaining product gaps.
