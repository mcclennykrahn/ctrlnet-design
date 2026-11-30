# Observation keyboard tracking

Candidate: `observation_keyboard_1796025448965130735`.
Baseline: `8776c697701ef54e2b6c621688efffb4abb8607f` (already reviewed and pushed).

Observation choices previously showed a keyboard outline, but used the same fill as neighboring selected or unselected rows. Added a darker green focus fill, matching border and inset left marker to the keyboard-focused label. The existing outline remains. This uses `:focus-visible`, so mouse selection does not leave a keyboard marker. Checkbox state, row dimensions and picker heights are unchanged.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_observation_keyboard_1796025448965130735/`.
Matched Chromium captures at 1440×900, 390×844 and 740×360 cover both edge and angle choices. The baseline stylesheet is pinned to the baseline commit. The focused check verifies Tab moves the marker, Space still toggles the last choice and scrolls it into view, no page overflow, and sample calculation Qxx starts with 0.6502 with 17 denominator rows.

The initial evidence harness used programmatic focus after mouse interaction and failed to activate keyboard styling. Corrected it to enter with Tab, regenerated both capture sets, and submitted the corrected evidence for independent re-review. Review also caught differing sibling-list scroll positions; reset both lists before every screenshot and regenerated matched evidence.

Validation: focused Chromium check PASS; dashboard five-width regression PASS; thesis calculation regression PASS. Full pytest: 1274 passed, 1 skipped, 2 xfailed (201.66s). Independent review results are recorded alongside the delivery JSON. Scope is Chromium and the bundled sample, not a broader accessibility or release certification. Existing acceptance and remaining gaps are unchanged.
