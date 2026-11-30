# Thesis point-library scrolling

Candidate: `point_library_scroll_1796018251552982464`.

The point library now shares the line and angle libraries' bounded 24rem scroll
region, sticky column headings and ID corner, inset dividers and visible keyboard
focus. A named region supports keyboard scrolling. Row editing and calculations
are unchanged.

Matched Chromium captures at 1440×900, 820×900, 390×844, 320×568 and 740×360
cover the tracked nine-point example before and after. The visible region changes
from 582px to 310px. Focused checks cover persistent headings and ID context,
local scrolling, keyboard access, final action visibility, unchanged row text and
count, page containment and absence of browser errors.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_point_library_scroll_1796018251552982464`.
Test and independent review results are recorded in that directory.

Scope is Chromium and the tracked sample. Nested scrolling adds a keyboard stop;
phone views require horizontal scrolling to inspect all coordinates, and a
neighboring coordinate can be partially clipped at the sticky ID divider.
Existing acceptance status and product gaps remain unchanged.
