# Map popup readability

Candidate `map_popups` improves dashboard Leaflet popup measurements with 12px text, brighter labels, separated rows, tabular values, and rounded status badges. A viewport-bounded content width avoids Leaflet's automatic grid sizing collapse. The close control is 44 × 44 CSS px with hover and keyboard focus styling; the title reserves space for it.

Chromium before/after screenshots cover point and observation popups at widths 1440, 1121, 1024, 390 and 320px, including 740px/640px phone heights. Focused checks verify text parity, horizontal containment, vertical map containment, no page errors, and Enter activation of the close button. Features are centered programmatically for repeatable captures. The larger cards cover more map area; arbitrary content, edge placement, and other browsers are outside this evidence.

Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_map_popups/`. Source scope is dashboard `.map-stage` popups. Existing acceptance and functional gaps remain unchanged. Unrelated database changes, protected target deletions, prompts and other dirt are excluded. The sample database checksum is unchanged during this run.

Validation: full pytest 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 376.21s. The full suite began before the final CSS refinements; focused browser captures and regression reruns use final source. Independent final review and focused pytest results are recorded in the artifact folder before commit.

Final-source verification: focused pytest **31 passed**; focused Chromium **PASS**; dashboard, thesis and robust/GNSS browser regressions **PASS** (all exit 0). Independent final re-review verdict is preserved in `independent_review.md`.
