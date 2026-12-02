# Full reports preserve the snooping removal limit

Candidate: `cn_product_report_removal_limit`; resumed from `866ac7d`, integrated onto `4e48eb7`.

Verified gap: measured results and their exports accepted the removal limit, but
full design reports ignored it. Report generation, HTML/Markdown/DOCX/PDF download
paths and report caches now carry `max_remove`. Dashboard full-report links follow
the input, including zero. The report CLI accepts `--measured-max-remove` and the
Python report functions accept `max_remove`. Invalid values fail validation before
auto-mode can silently omit the measured section. Omitted values retain defaults.
The reproduction command preserves the requested cap, including zero.
Reports describe snooping stops as cap or solvability protection, matching the UI.

This changes the removal policy only; full reports retain their own test/robust
defaults. The deterministic 80 mm synthetic blunder is test input, not reference
accuracy validation. Zero retains all 19 observations, one/default removes d3.

Evidence: `/workspace/ctrlnet-v08/cn_product_report_removal_limit/` contains focused
report tests, full pytest, Chromium removal-limit/dashboard/editor/thesis regression,
live imagery/fallback screenshots, and independent FAIL-then-PASS review.
The pre-existing HTML report path omits joint-snooping/repeated-observation
options that the other report formats forward; this remains a verified gap.
Remaining P1/P2 breadth, thesis decoupling, formats, CI and reports/docs need further
code-based audit. No thesis deletion, topology expansion or demo database changes.
