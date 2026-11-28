Dashboard editor entry
======================

Candidate: editor_entry. Replaced the small inline editor link with a bordered destination card, clear action label, secondary capability text and separate dashboard guidance. The native /thesis destination and existing focus ring remain. The taller entry requires more vertical scrolling.

Chromium before/after evidence at 1440, 820, 390 and 320px is under `/workspace/ctrlnet-v08/cn_frontend_visual_editor_entry`. Focused checks cover horizontal containment, minimum 44px target height, visible focus, Enter navigation and editor control availability. Independent review and a separate four-width focused rerun passed. Dashboard navigation/comparison/profile, thesis calculation and robust/GNSS browser regressions passed; focused pytest: 31 passed. Full pytest results are recorded in delivery artifacts (started shortly before the CSS edit; focused/browser checks used final source).

Existing acceptance and product gaps remain unchanged. Unrelated dirt and protected target deletions are excluded. SQLite checksum matched the start of this run. No deployment or broader maturity claim.
