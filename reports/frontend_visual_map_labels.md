# Map label readability and compact-screen decluttering

Candidate: `map_labels_1796005893280844718`.

Point names use 12 px semibold type instead of 10 px. Registration tooltips use
11 px tabular residuals instead of 9.5 px, with the name on a separate line.
Registration names are HTML-escaped. On screens at most 350 px wide, or at most
1024 px wide and 650 px tall, permanent registration text is hidden to leave
point names legible. Pink registration markers remain; marker titles and
keyboard/click popups expose names and exact residuals. The inspector is unchanged.

The unfinished map-label trials were resumed. Independent review rejected the
first stacked-label patch because it obscured P5 on the shortest maps. That FAIL
and rejected screenshots are preserved. Bottom/left label placements were also
rejected. The final compact-screen treatment addresses the observed regression.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_map_labels_1796005893280844718`.
Matched Chromium screenshots cover 1440×900, 820×900, 390×844, 320×568 and 740×360.
The sample default view has no visible label overlaps or clipping after the fix;
the baseline has two overlap pairs in the last two viewports. This is a sample
view result, not a general collision-avoidance system for arbitrary points/zoom.
Focused e2e checks exact residual text, keyboard popup access, layer toggles,
font sizes and document overflow. Dashboard and thesis regressions also run on
isolated copies of the tracked sample database.

Validation: 1,274 passed, 1 skipped, 2 xfailed (8 warnings; 202.49 s).
Focused Chromium e2e and dashboard/thesis regressions exited 0. Independent
re-review PASS follows the preserved initial FAIL. Node syntax and scoped diff
checks passed. No v0.8 acceptance, deployment or remaining topology/CRS gaps are
changed.
