# Ellipse scale input

Candidate: `scale_input_1796048367019636075` (new work).

The ellipse scale number input was 36px high. Increase it to 44px, widen it from 88px to 104px, and use right-aligned monospace tabular digits to make the editable scale easier to target and scan. The larger field increases the surrounding label height. At 390px the scale label moves onto a second row, adding about 50px to the controls area. Calculation logic and handlers are unchanged.

Matched Chromium evidence at 1440×900, 390×844 and 740×360 covers real passing/failing calculations, scale changes, checkbox toggling, focus and document containment. Full pytest, focused e2e, dashboard/thesis regressions and independent review are recorded under `/workspace/ctrlnet-v08/cn_frontend_visual_scale_input_1796048367019636075/`. Coverage is Chromium/sample only; existing acceptance and product gaps remain unchanged.
