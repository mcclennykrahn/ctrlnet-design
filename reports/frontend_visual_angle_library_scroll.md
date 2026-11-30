# Thesis angle-library scrolling

Candidate: `angle_library_scroll_1796017391890216058`.

The angle library now shares the line library's 24rem bounded scroll area, sticky
column headings and ID corner, inset dividers, and visible keyboard focus. The
angle heading aligns with its numeric values. A named region provides a keyboard
scroll target. Calculation and row action logic are unchanged.

Matched Chromium captures at 1440×900, 820×900, 390×844, 320×568 and 740×360
cover the tracked 14-angle example before and after, plus scrolled and keyboard
states. Its region shrinks from 887px to 310px. The focused check verifies local
scrolling, header/corner position, final-action visibility, keyboard scrolling,
unchanged row text/count, no page overflow and no browser errors.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_angle_library_scroll_1796017391890216058`.

Independent review PASS, including separate angle and line-library reruns at all
five viewports. Dashboard and thesis calculation regressions PASS. Full pytest
results are recorded with the stage artifacts.
The sample still requires local scrolling; evidence covers Chromium and this
sample, not arbitrary datasets or all browsers. Acceptance status and existing
product gaps are unchanged.
