# HTML report measured-policy consistency

HTML full-report downloads now forward the normalized joint GNSS snooping and
repeated-observation settings already used by Markdown/DOCX/PDF downloads.
Previously the HTML cache distinguished those settings but the renderer omitted
them, producing a default adjustment instead of the selected policy.

Regression tests exercise real report downloads for chi-square/F joint snooping
and mean/individual repeats, compare reproduction commands with Markdown, retain
an explicit zero removal cap, and revisit cached variants in reverse order.
The repeats Chromium scenario also checks and screenshots the downloaded HTML.

Evidence and final validation results:
`/workspace/ctrlnet-v08/cn_product_html_measured_policy/delivery.json`.
Fixtures validate policy propagation, not new reference-accuracy claims. The GNSS
fixture retains its existing Ghilani/Wolf source citation under data/reference.
