# Denominator numeric columns

Candidate: `numeric_columns_1796029377060701584`.

The denominator table now uses a monospace font with tabular digits for edge lengths, denominators and tolerance comparisons. A subtle vertical divider separates the endpoint column from the numerical columns. This makes digit positions easier to compare between rows while keeping endpoint names in the existing interface font. Wider numbers can require more horizontal scrolling in narrow panels.

Matched Chromium screenshots cover 1440×900, 390×844 and 740×360 using actual sample calculations with passing and failing tolerances. The focused harness checks the numerical font, divider, unchanged Qxx and 17 observations, failure styling, keyboard scrolling and document containment. Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_numeric_columns_1796029377060701584`.

The initial independent run exposed overlapping test actions after grade changes. The focused harness now waits for handler completion before the next action. Independent re-review and regression outcomes are recorded in the stage artifacts. Scope is limited to Chromium and the supplied sample; existing acceptance and remaining gaps are unchanged. Unrelated sample database changes and docs/target deletions are excluded.
