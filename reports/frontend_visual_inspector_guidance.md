# Inspector guidance

Candidate: `inspector_guidance_1795903395` (new work).

The dashboard inspector previously started with a small, undifferentiated paragraph. It now shows a bordered guidance card with a clear title, a short instruction and three readable descriptions of selectable map objects. Switching scenarios restores the same guidance; selecting a point still replaces it with measured values. Styles apply only to the guidance card. The taller empty state adds vertical scrolling, especially on phones.

Chromium before/after evidence covers 1440, 820, 390 and 320px, initial and switched scenarios, and selected-point inspection. Focused checks cover text, containment, replacement by measurements and page errors. Broader validation and independent review are recorded in `/workspace/ctrlnet-v08/cn_frontend_visual_inspector_guidance_1795903395` with exact outcomes in the delivery summary.

Existing acceptance status and unresolved product gaps are unchanged. This is a bounded visual improvement, with no release-readiness claim. Existing database/helper dirt and protected `docs/target` deletions are excluded.

Validation: pytest **1274 passed, 1 skipped, 2 xfailed** (8 warnings, 191.45s). Five-width dashboard and thesis calculation regressions passed. Review identified overlapping GCPs in the initial selection test; the final test hides that layer and explicitly requires network coordinates and precision fields. Original selection screenshots depict GCP inspection; corrected captures and the retained auxiliary harness timeout are explained in the artifact `provenance.md`.
