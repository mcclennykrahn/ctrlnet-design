# Dashboard DEM profile status

The profile status now uses 12px text, a subdued blue background, and a border. It aligns with the heading when space permits and wraps below it when the reprojected-map instruction needs more room. The additional row takes a little more vertical space on narrow screens. Profile calculation and basemap switching continue to use the existing paths.

The focused Chromium check captures idle, drawn, and reprojected instructions at 1440, 1024, 390, and 320 CSS pixels. It also checks a sample profile calculation, switching back to offline mode, page and header containment, and JavaScript errors. The five-width dashboard regression covers map layout, layer toggles, scenario switching, and a sample profile. Independent review passed.

Evidence is in `/workspace/ctrlnet-v08/cn_frontend_visual_profile_mode_1795921094886432945/`.
