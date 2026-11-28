# Terrain status notice

Candidate: terrain_notice_1795907343. New bounded dashboard visual work, following the closed pushed status-footer delivery ffc8d4d.

The terrain status now uses a bordered 12px card with tabular numbers and long-message wrapping. Desktop positioning keeps the card inside the map and reserves room for zoom controls. Phones retain the existing document-flow position. Empty status remains hidden and the existing live region and loading behavior are preserved.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_terrain_notice_1795907343`. Chromium captures at 1440, 1100, 820, 390 and 320px use a synthetic long terrain diagnostic. Baseline route fulfillment uses HEAD HTML/CSS; final captures use working source. This is layout evidence, not a terrain accuracy claim. Initial review failures (panel overlap, then zoom overlap) were corrected; see independent_review.md. Initial harness asynchronous-update race and baseline route callback error were corrected before final captures.

Larger notices cover more map area and add document height on phones. Existing product acceptance and functional gaps remain unchanged. Unrelated SQLite/script dirt and protected docs/target deletions are excluded.

Validation results are recorded in the stage artifact directory; delivery JSON records final outcomes.

Final validation: pytest 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 176.29s. Focused five-width Chromium, final five-width dashboard regression, thesis calculation regression, and independent re-review PASS. Full pytest began before final desktop CSS refinements; final browser checks and reviewed source hashes cover those refinements.
