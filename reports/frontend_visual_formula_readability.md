The thesis principles cards now show formulas at 14px, increased from 12.5px. This improves the small mathematical text and subscripts while preserving the expressions and existing wrapping behavior. Cards become taller and require more scrolling.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_formula_readability_1795955543154632526`.

Chromium before/after at 1440, 1024, 768, 390 and 320px passed: formula text parity, formula/document containment, stage visibility and no page errors. Desktop and phone screenshots inspected. Thesis calculation and five-width dashboard regressions passed. Full pytest: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 221.13s; exit 0. Pytest began just before the final CSS correction; final browser checks load the final stylesheet. Independent review PASS, including an independent five-width Chromium rerun and screenshot inspection.

Initial harness failures and corrected selector edit are documented in provenance.md with retained logs. Before/after folders contain the successful final captures. Protected docs/target deletions and unrelated database/runner dirt are excluded. Existing acceptance and gaps remain unchanged.
