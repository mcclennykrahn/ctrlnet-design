# Library keyboard row tracking

Candidate: `library_row_tracking_1796020698919051933`.

Point, line and angle libraries now distinguish the focused editing row from
pointer hover using a stronger pale green fill and a 3px inset green accent on
the sticky ID cell. The existing control focus outlines remain in place. The
accent stays within the cell, without changing table geometry or row content.

Matched Chromium captures cover 1440×900, 390×844 and 740×360 for all three
libraries. Focused checks verify the active-row fill/accent, focus ownership,
unchanged row text, page containment and restoration of the alternating row
color after focus leaves. Evidence, regression results, full pytest output and
independent review are recorded under
`/workspace/ctrlnet-v08/cn_frontend_visual_library_row_tracking_1796020698919051933`.

Scope: the tracked sample in Chromium. This changes visual feedback only;
existing nested scrolling and narrow-screen column clipping remain. Existing
acceptance status and remaining product gaps are unchanged.
