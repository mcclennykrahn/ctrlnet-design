# Thesis export preview keyboard focus

The coordinate and angle export previews are named keyboard stops with a green
inset focus outline. Tab moves from the header close button to the preview and
then to Copy. In an overflowing preview, Page Down scrolls the exported text
inside the dialog. A short preview also adds a tab stop.

Chromium before and after captures cover 1440×950, 390×640, 320×568 and 740×360.
The focused check compares both previews and the clipboard against the export
API text. It also checks the tab order, scrolling at 740×360, and Escape
dismissal. The thesis calculation and responsive dashboard browser regressions
are recorded alongside full pytest and an independent review.

Evidence in `/workspace/ctrlnet-v08/cn_frontend_visual_export_preview_focus_1795994906414725560/`.

Full pytest ran with 1274 passed, 1 skipped, and 2 xfailed. Independent review passed.
