# Profile chart legend

Candidate `profile_legend_cards`: new work after the pushed offline-selector delivery.

The dashboard profile legend uses 12px labels and separated entries with more spacing, a border and a shared panel background. A responsive grid places entries in one column when the panel cannot fit two 140px columns. Terrain remains a solid line and the curvature/refraction sightline remains dashed; chart data and calculations are unchanged. The taller legend increases panel scrolling.

Chromium before/after evidence at 1440, 820, 390 and 320px covers clear and obstructed profiles. Focused checks retain the API-derived values, line styles, obstruction markers and chart containment. Evidence and independent review: `/workspace/ctrlnet-v08/cn_frontend_visual_profile_legend_cards/`. Full pytest and dashboard/thesis regression results are recorded there. This is a bounded visual change with no maturity or acceptance claim.

Prior offline-selector commit `943d2da` is already on origin/main and has independent PASS, 1274 passing pytest tests and passing dashboard/thesis regressions in its artifact folder. Its stale delivery metadata is reconciled separately. Unrelated SQLite changes, helper-script dirt, prompts and protected target deletions remain excluded.

Validation: pytest 1274 passed, 1 skipped, 2 xfailed; independent review and focused/dashboard/thesis regressions PASS. An artifact naming collision overwrote some earlier profile-legend evidence. The original delivery metadata and review transcript remain; the old folder's collision notice labels historical reconstructions. New evidence is isolated in the `_cards` folder; original-file preservation is not claimed.
