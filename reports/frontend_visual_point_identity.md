# Keep point IDs visible while scrolling the thesis point table

On the thesis page, scrolling the point library to reach the status and delete controls could move the point ID completely out of view. The first column now stays at the left edge. Its divider distinguishes it from any partially visible coordinate to its right. The cell background follows the existing alternating rows, hover and focus states.

## Chromium evidence

The baseline and final captures cover 1440, 768, 390 and 320 CSS pixels at the start and end of the local scroll region. The 390px and 320px baselines scrolled the ID column out of view. In the final captures, the ID header and cells stay aligned with the left edge and the row controls remain visible at the scrolled end. The two wider layouts fit without horizontal scrolling. The focused test verifies document containment and a point status change through the normal PATCH request at each width.

Independent review passed after the header wrapping and divider were corrected. The reviewer also exercised a simulated 80-digit ID at 320px. Long IDs can increase row height. Part of a coordinate can be clipped at the divider while scrolling.

Candidate evidence is under `/workspace/ctrlnet-v08/cn_frontend_visual_point_identity_1795953372677897336`. The folder contains before and after screenshots, measured geometry, independent review and regression output.

## Test results

1274 passed, 1 skipped, 2 xfailed, 8 warnings in 175.74s (0:02:55). The thesis calculation and five-width dashboard regressions passed.
