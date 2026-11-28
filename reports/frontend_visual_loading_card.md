# Dashboard loading card

The startup overlay now presents a bordered, padded card with a clear heading, secondary loading message and larger spinner. Fixed viewport positioning keeps feedback centered on stacked phone pages. Reduced-motion preferences stop the spinner and transition; the hidden state removes the status from visibility.

Chromium before/after captures cover 1440×900, 390×740 and 320×640 with normal and reduced motion. The focused harness holds the actual initial project request, captures loading, releases the response and checks dismissal and scenario switching. Independent review and a separate six-case rerun passed. Five-width dashboard interaction regression and thesis calculation regression passed. The thesis runner needed the installed Chromium path; its rerun redirects screenshots to this stage instead of existing evidence.

Evidence and the final full pytest summary are under `/workspace/ctrlnet-v08/cn_frontend_visual_loading_card`. Scope is presentation; existing acceptance and functional gaps remain unchanged. The pre-existing engineering disclosure above the scrim remains visible. Dismissal is immediate rather than faded. Unrelated SQLite changes and protected target deletions are excluded from this delivery.
