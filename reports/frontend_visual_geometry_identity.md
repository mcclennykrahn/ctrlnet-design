The thesis line and angle tables pin row numbers during horizontal scrolling. A thin divider separates the numbers from the measurements, and the pinned cells follow each row’s stripe and focus colors.

Chromium passed at 1440, 1024, 768, 390 and 320px. At 320px, the line and angle tables scrolled 37px and 11px respectively. Before the change, the row numbers moved with the table. They now stay at the left edge while Delete remains reachable by keyboard. An adjacent endpoint can be clipped at the scrolled edge and is fully visible again when scrolling back.

The thesis calculation and dashboard regressions passed. Full pytest recorded 1274 passed, 1 skipped, 2 xfailed and 8 warnings in 215.74s. Independent review passed after retrying a browser server startup timeout. Review also confirmed the keyboard focus outline and observed that a synthetic 199-character label creates a tall wrapped row.

[Before and after captures, metrics and review](/workspace/ctrlnet-v08/cn_frontend_visual_geometry_identity_1795964176173830793)
