# Calculation status badge

Candidate: `status_badge_1796042833506051582`.

The result status badge uses 13px type with an explicit 20px line height, more vertical space, and a bordered circular check or exclamation symbol. These distinct symbols supplement the existing Chinese status text and green/red palette. CSS generated-content alternative text is empty so the decoration does not repeat the label to assistive technology. The badge occupies slightly more space and may wrap the weakest-point label sooner.

Chromium before/after evidence covers real passing calculations and an actual failing calculation using the 0.1mm tolerance control at 1440×900, 390×844 and 740×360. The focused harness checks the symbols, badge size, calculation output, denominator rows, scrolling and containment. Initial independent review caught a test error that equated failing individual edges with overall failure; the corrected harness exercises the overall tolerance separately.

Evidence, test results and independent review: `/workspace/ctrlnet-v08/cn_frontend_visual_status_badge_1796042833506051582`. Validation is limited to Chromium and supplied samples. Existing acceptance and remaining gaps are unchanged. Unrelated database dirt, prompt files and protected docs/target deletions are excluded.

Existing limitation observed while constructing evidence: changing tolerance after a result can leave Calculate disabled through nested busy handling. The focused badge test reloads the sample and sets tolerance before calculating. This CSS change does not address that application behavior.
