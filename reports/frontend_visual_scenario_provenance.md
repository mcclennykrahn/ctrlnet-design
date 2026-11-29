# Scenario provenance readability

Candidate: scenario_meta_1795917754012342176

Parent-scenario and snapshot identifiers beneath the dashboard scenario measurements now use separate labeled rows, 12px text, a subtle enclosing border, and wrapping monospace values. Existing content and switching behavior are unchanged. The extra vertical space increases sidebar scrolling.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_scenario_meta_1795917754012342176`.
Chromium before/after at 1440, 820, 390 and 320px covers real default and optimized scenario summaries. Focused checks cover font size, horizontal containment and scenario switching. Full pytest, dashboard/editor regression, and independent review outcomes are recorded in the stage delivery JSON and review. No product acceptance or feature-support claims are added.
