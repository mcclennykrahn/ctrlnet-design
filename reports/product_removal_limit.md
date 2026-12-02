# Project measured-adjustment removal limit

Verified gap: the planar, levelling, GNSS and hybrid engines accepted `max_remove`, but
`run_measured_adjustment` and `ctrlnet adjust` did not expose it. The CLI now accepts
`--measured --max-remove N`; zero retains observations and reports flagged residuals
without automatic snooping removal. Separate networks get independent limits; a hybrid
network gets one limit per snooping pass (including VCE passes). Optional robust IRLS
remains independent. Omitting the option preserves existing behavior and cache keys.
Explicit limits have distinct cache keys. Invalid limits fail before adjustment.

Exercising the hybrid limit uncovered a NumPy boolean in `stopped_by_limit` that prevented
JSON cache serialization. It is now a Python bool. Independent review also found the
hybrid Markdown omitted the limit notice; that notice now exposes unresolved outliers.

Tests exercise synthetic planar blunders, deliberately corrupted levelling/GNSS fixture
observations, mixed separate/hybrid project runs, cache isolation and actual CLI JSON/MD
output and validation. These are behavioral checks, not new reference accuracy claims.
The web UI is unchanged; its existing measured-panel Chromium regression is retained.

Evidence and final validation results:
`/workspace/ctrlnet-v08/cn_product_removal_limit/delivery.json`.

Remaining scope: web/API controls for this limit are not included. P1/P2 breadth still
needs auditing; this delivery does not certify completion of the product roadmap.

Integration recovery (2026-12-02): the earlier local commit was reviewed but lacked
its delivery marker and was not on origin. Rebased onto upstream a649941 rather than
replaying completed upstream work. Resolved CLI validation and cache-option conflicts
by retaining both custom reliability settings and the removal limit. Added a real CLI
joint-option regression with interleaved default/custom cache checks. Independent
integration review PASS; focused regression 57 passed. New Chromium measured-panel
and /thesis regressions passed; screenshots are in the stage artifacts. The full-suite
integration result is recorded in delivery.json. No live imagery claim is made.
