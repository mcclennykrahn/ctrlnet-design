# Thesis map controls

The thesis map zoom buttons now have 44px square targets and an inset green keyboard focus outline. This is a new change beyond the resumed map-scale work, which increases the scale label to 13px, darkens it, and uses a solid light background. Both remain scoped to the thesis stylesheet.

Chromium evidence at 1440, 768, 390 and 320 CSS pixels covers two zoom levels, live distance updates, target dimensions and keyboard focus. The new control baseline is copied from the immediately preceding scale-only capture. The scale's original baseline is retained separately. Existing narrow-screen attribution overlaps part of the scale's bottom rule; the distance label remains readable.

Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_map_controls_1795932576486972595/` and `/workspace/ctrlnet-v08/cn_frontend_visual_map_scale_1795931147274219208/`. These contain independent reviews, focused checks, screenshots, thesis calculation and dashboard regressions, and pytest output. No product acceptance or feature gaps are closed by this visual change.

The isolated browser-test database helper also excludes SQLite WAL/SHM sidecars when linking sample resources, preventing links to mutable sample sidecars. This does not establish snapshot consistency under concurrent writers.
