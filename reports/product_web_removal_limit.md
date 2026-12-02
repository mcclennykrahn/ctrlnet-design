# Dashboard measured-adjustment removal limit

Candidate: `cn_product_web_removal_limit`. Baseline: `b4de922`.

The measured project engine and CLI already accepted `max_remove`, but the measured
HTTP route and dashboard did not expose it. This increment adds a nonnegative
optional query parameter and dashboard input. Blank preserves engine defaults;
zero flags suspect measurements without automatic snooping removal. The same
query is used for all measured-panel export links. Robust estimation remains an
independent option, explicitly explained in the input tooltip and user guide.
Separate networks each use their own limit; hybrid VCE uses it per snooping pass.

The result summary warns when suspect observations remain after a cap or solvability
safeguard stops snooping. Independent review initially failed because GNSS uses the
same stop flag for both reasons; the original “cap reached” warning was corrected
in both the hybrid and separate renderers, then independently re-reviewed PASS.

Validation evidence lives in `/workspace/ctrlnet-v08/cn_product_web_removal_limit/`:

- Focused project/API tests: 20 passed; independent project/network run: 34 passed.
- New Chromium synthetic-blunder workflow: limit 0 keeps all 19 observations;
  limit 1 and blank/default remove `d3`, leaving 18. Export CSV retains flagged
  status at zero. Screenshots show the input, failed global test and flagged rows.
- Existing measured-panel, neutral-editor and `/thesis` Chromium regression passed.
- Real imagery regression rendered 12 dashboard / 15 editor Esri tiles and 12
  dashboard OSM tiles; forced tile failures correctly fell back to offline DEM.
- Full pytest: 1975 passed, 3 skipped, 2 xfailed, 8 warnings in 292.86s.
  Skips: optional ezdxf, pandoc and pyproj unavailable; two existing thesis xfails.

The fixture is deterministic synthetic data, not an external accuracy reference.
This delivery adds no new adjustment algorithm or reference-validation numbers.
The separate design-report endpoint `/api/report` does not yet expose the cap;
measured-panel Markdown exports do. Broader P1/P2 and P3+ roadmap items remain open.
No thesis files or docs/target were deleted; sample SQLite is unchanged.
