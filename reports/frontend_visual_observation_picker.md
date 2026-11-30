# Observation picker height

Candidate: observation_picker_height_1796024564623789989.

The thesis observation lists previously had a fixed 148px cap. Replace it with
`clamp(148px, 32vh, 244px)` so taller screens show more choices while short
landscape screens retain the previous compact height. This applies consistently
to existing and added edge/angle pickers; empty-list styling remains unchanged.
No selection or calculation code changes.

Evidence: /workspace/ctrlnet-v08/cn_frontend_visual_observation_picker_height_1796024564623789989.
Matched Chromium captures use pinned fe5349b CSS for the baseline at 1440×900,
390×844 and 740×360. Baseline lists show three fully contained label boxes;
the taller-screen change shows five complete rows at a 244px cap, while the
short view keeps three rows at 148px. The focused script checks local keyboard scroll access, selection toggle
and restoration, document containment and unchanged sample calculation values.

Focused Chromium checks, dashboard and thesis calculation regressions PASS.
Full pytest: 1274 passed, 1 skipped, 2 xfailed, 8 warnings in 243.13s.
Independent review is required before commit/push; its verdict is recorded
in the stage artifact directory and delivery JSON.

Limitations: Chromium and the tracked sample only. Taller lists move following
controls lower in the existing panel scroller. Selection rerenders the picker
and loses focus, so the interaction check explicitly refocuses before restoring
the selection; this existing behavior is outside this CSS-only change. Existing
acceptance status and remaining product gaps are unchanged.
