Version navigation action targets
=================================

Candidate: version_targets. Enlarged dashboard version destinations from 36px to 44px minimum height and parent-version buttons from 32px to 44px, with larger padding and 44px minimum width. CSS only; rows occupy more vertical space in the existing scrollable panel.

Chromium baseline and final evidence at 1440, 1024, 820, 390 and 320px lives under `/workspace/ctrlnet-v08/cn_frontend_visual_version_targets`. Focused checks cover target dimensions/containment, focus visibility, Enter version activation, Space parent activation, comparison, layer toggling and profile rendering. An initial harness failure caused by screenshot scrolling before viewport geometry measurements was corrected by resetting window scroll before measurements; initial failure logs retained. Existing acceptance and product gaps unchanged. Independent review and complete test results are recorded in the stage delivery artifacts.
