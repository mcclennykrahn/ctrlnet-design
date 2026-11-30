# Responsive denominator result height

The fixed 180px result scroller showed only four complete observations even on tall screens. The result panel now uses `clamp(180px, 32vh, 300px)` so tall desktop and phone screens show more rows, while short landscape retains the existing compact height. Sticky headings, numeric emphasis and keyboard scrolling remain available.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_result_height_1796026826867608355`. Chromium before/after at 1440×900, 390×844 and 740×360 uses baseline CSS pinned to e343800. Real sample calculations preserve Qxx and 17 denominator rows; focused checks cover panel geometry, containment, hover and keyboard scrolling. Dashboard and thesis calculation regressions pass. The initial geometry assertion confused inner and outer box height; the harness was corrected before independent re-review.

Scope: sample data and Chromium, with existing acceptance and remaining product gaps unchanged. Full pytest and independent review results are recorded alongside evidence. Unrelated sample database changes, prompt files and docs/target deletions are excluded from delivery.

Final validation: independent re-review PASS; focused e2e, dashboard and calculation regressions PASS. Pytest: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 255.23s. No remaining concern found within the tested scope.
