# Offline MBTiles selector

Candidate: `offline_selector` (new work after the closed loading-card delivery).

The dashboard's MBTiles field now places its selector below the label at full available width and shares the scenario controls' 44px minimum height, typography, border and focus treatment. Chromium measured the baseline target at 36px. The baseline already appeared dark due to shared styling; this delivery makes no light-to-dark claim. The taller row uses more vertical space.

Evidence: `/workspace/ctrlnet-v08/cn_frontend_visual_offline_selector/`. Before/after Chromium at 1440, 820, 390 and 320px cover the actual sample page. Focused checks verify target size, containment, keyboard focus, the off option, layer toggling and scenario switching. The sample has only the off option: selecting a real MBTiles dataset is outside this evidence.

Validation results and independent review are recorded with the delivery artifacts. Existing acceptance and gaps remain unchanged. Unrelated SQLite dirt, untracked scripts/prompts and protected `docs/target` deletions are excluded from this commit.
