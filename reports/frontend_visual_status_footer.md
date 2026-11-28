# Responsive status footer

Candidate: `status_footer_1795905732`.

The responsive dashboard footer previously presented mode, coordinates, CRS and attribution as equally weighted lines. At widths up to 1024px, three bordered cards now separate the current status, map coordinates and coordinate reference. Muted headings clarify the values; attribution remains a quiet full-width line. Desktop styling remains unchanged. The footer is taller on small screens and remains after the panels in document flow.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_status_footer_1795905732` contains Chromium before/after footer, context and coordinate-length captures at 1440, 820, 390 and 320px. Coordinate-length screenshots use explicit synthetic text, not a measured map position. Focused checks also switch scenarios and check containment. Dashboard regression covers five widths and layer/profile interaction; thesis regression covers calculation behavior. Full pytest results are recorded in the artifact directory.

Independent review initially rejected the “interaction mode” label because scenario switching replaces that value with a scenario summary. The heading was corrected to “current status” and final review evidence is retained alongside the original finding. No acceptance or product-maturity claims change. Existing gaps and unrelated working-tree changes remain untouched.
