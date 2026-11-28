# Dashboard error banner

The dashboard now wraps long diagnostic identifiers within its error banner. A 14px font, 1.5 line height, opaque plum background and rose leading border keep the diagnostic readable against the map and panels.

Chromium screenshots cover 1440×900, 390×740 and 320×640. The focused script returns a simulated HTTP 503 from the registration endpoint after a user clicks reload. The 64-character identifier overflowed the original banner at both phone widths. After the change the entire diagnostic fits at all three widths. The five-width dashboard regression passed layer toggling, scenario switching, profile rendering and map containment. Independent review passed.

Evidence is under `/workspace/ctrlnet-v08/cn_frontend_visual_dashboard_error_banner`, including the full pytest summary in `pytest.txt`.
