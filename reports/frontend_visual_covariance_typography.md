# Covariance summary typography

Candidate: `covariance_type_1796050641364052889` (new work).

Use the numeric table's monospace font stack for the Qxx and Qyy summary values. Their decimal digits and punctuation now share a consistent numeric face with the detailed results. Existing tabular numerals, size, wrapping, card layout and calculation logic remain intact. The M accuracy text and observation count retain their existing typography.

Evidence is recorded under `/workspace/ctrlnet-v08/cn_frontend_visual_covariance_type_1796050641364052889/`: matched Chromium before/after at 1440×900, 390×844 and 740×360; passing/failing sample calculations, numeric scale entry, checkbox toggles and keyboard table scrolling. The focused harness also checks that covariance values fit their cards. Full pytest, dashboard/editor regression and independent review outcomes are recorded there.

Coverage is Chromium with the sample network. Font availability varies across systems. This does not add product capabilities or change existing acceptance and remaining gaps.
