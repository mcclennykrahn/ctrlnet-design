# Point-library coordinate headings

Candidate: `coordinate_headings_1796022082638216125`.

Right align the longitude, latitude, northing and easting column headings with
their numeric values. This brings the point library into line with the numeric
headings already used by the line and angle libraries. The type label retains
its left alignment. The change is scoped to four point-table header cells.

Chromium before/after evidence covers 1440×900, 390×844 and 740×360, at both
horizontal scroll ends. Before captures serve the committed baseline CSS from
`7ec1193`; after captures use the working source. Focused checks cover heading
alignment, unchanged point content, viewport containment and the sample
calculation. Full pytest, calculation and workspace regressions and independent
review are recorded in
`/workspace/ctrlnet-v08/cn_frontend_visual_coordinate_headings_1796022082638216125`.

Scope is a small visual consistency fix, verified in Chromium with the sample.
Existing narrow-screen horizontal scrolling remains necessary. Acceptance and
remaining product gaps are unchanged.
