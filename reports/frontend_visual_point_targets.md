# Point table action targets

Point status selectors and delete buttons now have 36px heights, up from 30px. Delete buttons also have a 44px minimum width. This adds 6px per populated row and preserves the table's horizontal scrolling on narrow screens.

Chromium before/after captures cover 1440, 768, 390 and 320px, with keyboard focus, target measurements, document containment and a fixed-state edit. Full pytest: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 195.19s. Independent review and its four-width rerun: PASS. Five-width dashboard and thesis calculation regressions: PASS.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_point_targets_1795947616725447052`.

An earlier network-settings trial changed overridden CSS and produced no visual improvement. It was rejected by review and reverted; its evidence remains separately recorded. Existing acceptance and product gaps are unchanged.
