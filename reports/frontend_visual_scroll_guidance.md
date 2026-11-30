# Denominator scroll guidance

Candidate: `scroll_guidance_1796043434694018646` (new work).

The denominator table overflowed in the 390px phone view while its horizontal-scroll guidance stayed hidden: the old container threshold was 280px, below the measured 338px result panel. Increase the threshold to 440px and give the existing instruction a pale green background, border and padding so it reads as guidance next to the table.

Matched Chromium before/after evidence covers 1440×900, 390×844 and 740×360 with real passing and failing calculations. The phone instruction becomes visible; desktop and landscape instructions remain hidden where the table fits. Keyboard scrolling, sticky row identity, numerical results and document containment are checked. This is a CSS container-width heuristic, not dynamic overflow detection; unusually long values or other fonts may overflow outside this range. The instruction adds vertical space on narrow panels.

Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_scroll_guidance_1796043434694018646/`. Validation results and independent review are recorded there. No change to existing acceptance or remaining product gaps; Chromium/sample coverage only. Existing tolerance-edit nested-busy behavior documented by the previous delivery is outside this change.
