# Ellipse visibility checkbox

Candidate: `checkbox_1796050110952952729` (new work).

Increase the native ellipse visibility checkbox from 16px to 20px and use a pointer cursor on the checkbox and its clickable label. The existing label target and focus outline remain in place. The larger checkmark is easier to distinguish beside the scale field without changing the controls' wrapping in the captured layouts. No calculation or persistence logic changes.

Matched Chromium screenshots at 1440×900, 390×844 and 740×360 cover passing/failing sample calculations, label-click off/on toggles, scale entry, keyboard focus, table scrolling and document containment. Evidence, full pytest, dashboard/thesis regressions and independent review are recorded under `/workspace/ctrlnet-v08/cn_frontend_visual_checkbox_1796050110952952729/`.

Coverage is Chromium on the sample network; native checkbox appearance can vary across browsers and operating systems. The harness checks toggle state and successful API responses, without directly asserting polygon visibility or saved payloads. Existing acceptance and product gaps remain unchanged.
