# Thesis point-entry hint

The populated thesis point panel now presents its map-entry instructions in a pale green callout with 13px text, 1.6 line height, and spacing before the point table. The existing empty-project visibility rule and instruction text remain intact. At narrow widths the hint wraps and uses additional vertical space.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_point_hint_1795925480747406415/`. Chromium before/after captures and containment checks cover 1440, 768, 390, and 320 CSS pixels with example 1 loaded; the harness also checks hiding the hint in map-only mode. The thesis calculation regression passed (9 points, 17 lines, 14 angles). Full pytest and independent review results are recorded in the same evidence directory.
