# Thesis map caption readability

Candidate: `map_caption_1795940000083627006`. Baseline: `8532af6` (already pushed and recorded).

The thesis map caption now uses 13px text, darker colors, wrapping coordinate text and a bordered 36px dashboard link. Only caption CSS changes; existing navigation and mouse-coordinate behavior are preserved. The taller caption reduces available map height in map-only mode.

Validation: Chromium before/after at 1440, 768, 390 and 320px in full/map stages; eight cases pass with live coordinates, caption/document containment and dashboard link actionability. Independent review PASS with separate eight-case rerun. Dashboard regression passes five widths; thesis regression preserves example 1 results (Qxx 0.6502, Qyy 0.3039 and 17 denominator rows). Full pytest: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 205.32s (0:03:25); exit 0, isolated checkout containing final CSS.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_map_caption_1795940000083627006` (before/, after/, review/, independent_review.md, pytest.txt, dashboard-regression.txt, thesis-regression.txt, provenance.md).

No acceptance status or existing gaps change. Protected docs/target deletions, sample database dirt and prompt/log files remain excluded.
