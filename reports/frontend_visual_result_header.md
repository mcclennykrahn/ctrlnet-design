# Sticky denominator header divider

Candidate: `result_header_1796027262257266869`.

The denominator table's collapsed borders left its sticky header without a persistent lower boundary when rows scrolled underneath. A muted green 2px inset divider now separates labels from observations, including the sticky first-column corner. No calculation or layout dimensions change.

Chromium before/after evidence at 1440×900, 390×844 and 740×360 uses real sample calculations, vertical and horizontal table scrolling, passing and failing tolerance values, keyboard scrolling and document overflow checks. Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_result_header_1796027262257266869`.

The initial outer-shadow implementation failed independent visual review because table rows painted over it despite computed-style checks passing. Independent re-review PASS confirmed the corrected divider is visible in all three viewport captures, with a fresh focused run. Calculation and five-width dashboard regressions passed. The full pytest result is recorded in the artifact delivery JSON.

Scope: Chromium and supplied sample only. This small visual change does not close existing product gaps or establish release maturity. Existing sample database dirt and docs/target deletions are excluded.
