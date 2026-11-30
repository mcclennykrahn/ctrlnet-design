# Error ellipse control surfaces

Candidate: `ellipse_controls_1796044871304797080` (new work).

The result panel's error ellipse labels blend into its green background. Give each label a white surface with a muted green border and a minimum height of 44px. Add an explicit green keyboard focus outline to the checkbox and scale input. Existing labels, values and handlers stay in place. The larger targets may wrap earlier and increase panel height on narrow screens.

Matched Chromium captures cover desktop 1440×900, phone 390×844 and short landscape 740×360, including focused controls and actual passing/failing calculations. Focused checks also cover numerical results, denominator scrolling and document containment. Evidence and independent review: `/workspace/ctrlnet-v08/cn_frontend_visual_ellipse_controls_1796044871304797080/`. Full pytest and dashboard/thesis regression results are recorded separately there. Coverage is Chromium/sample only; existing acceptance and remaining gaps are unchanged.
