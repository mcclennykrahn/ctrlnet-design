# Thesis map scale and provider credits

The map scale and provider credits now share a wrapping row. The scale stays at its calculated width. Credits sit at the right edge and wrap below the scale when the two controls need more room.

Chromium before and after screenshots cover 1440, 768, 390 and 320 CSS pixels on the offline DEM, road and satellite selections. The baseline showed overlap on all three selections at 320 pixels and on road and satellite at 390 pixels. The revised layout keeps both controls within the map and clear of each other in every captured view. The focused check also exercises zoom-driven distance updates and verifies that the OpenStreetMap credit link can receive pointer input. Road and satellite requests use a local mock tile fixture.

The [stage evidence](/workspace/ctrlnet-v08/cn_frontend_visual_scale_spacing_1795938165495522516) includes the screenshots, focused check, thesis calculation and dashboard regressions, full pytest output, and independent review.
