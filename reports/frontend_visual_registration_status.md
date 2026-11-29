Registration status readability

Candidate: registration_status_1795910036383026610. Replaces the dashboard's 10px unframed registration status with 12px text, 1.7 line height, padded border/background and wrapping. Existing status messages and behavior remain unchanged. Taller content adds sidebar scrolling.

Evidence: /workspace/ctrlnet-v08/cn_frontend_visual_registration_status_1795910036383026610. Chromium before/after at 1440, 1024, 390 and 320px; independent review and rerun recorded separately. Dashboard regression covers five widths, layer toggle, scenario switch and profile; thesis regression covers sample precision calculation. Reload check establishes available action and populated status, not completion of a fresh request. This is bounded presentation polish; existing acceptance and remaining gaps are unchanged.
