# DEM profile axis labels

Candidate `profile_axis_labels_1795997528910281643` gives the dashboard's DEM
profile wider margins for larger, higher-contrast elevation and distance
labels. The labels use tabular digits and grow more slowly on wide stacked
charts. The SVG is 10 viewBox units taller and the plot is 12 units narrower
to make room for the labels.

At 320 × 568, the measured rendered label size increased from 7.47 to 11.95 CSS
px. At 1440 × 900 it increased from 9.94 to 15.91 CSS px. Matched Chromium
captures cover clear and obstructed profiles at five desktop, tablet, portrait
and landscape viewports. Checks confirm that labels fit without overlap,
reported values stay the same, and the obstruction marker remains visible.
Browser coverage is limited to Chromium and the sample DEM routes.

Independent review passed. Dashboard and thesis Chromium regressions passed.
Evidence is in
`/workspace/ctrlnet-v08/cn_frontend_visual_profile_axis_labels_1795997528910281643/`.

Full pytest reported 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 187.93s (0:03:07).
