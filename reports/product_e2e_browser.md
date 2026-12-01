# Review: e2e browser selection (CTRLNET_CHROME)

## Change
- New `scripts/e2e_browser.py::chrome_executable()`: `CTRLNET_CHROME` → legacy `CHROMIUM_EXECUTABLE`
  → first existing of `/opt/ungoogled-chromium/chrome`, `/usr/bin/google-chrome`, `/usr/bin/chromium`,
  `/usr/bin/chromium-browser` → `None` (Playwright's bundled Chromium). An env var that names a missing
  file raises `FileNotFoundError` instead of silently falling back.
- 122 `scripts/*.py` rewritten (304+/182−): hard-coded `/opt/ungoogled-chromium/chrome` and the ad-hoc
  `CHROMIUM_EXECUTABLE` blocks replaced by the helper; launches without a path now pass it too.

## Self-review
- `rg "executable_path=['\"]" scripts` → no literal paths remain; 123 files reference the helper.
- All 122 changed scripts byte-compile; ruff E9/F63/F7/F82 clean (fixed one F821 in the imagery script).
- Precedence checked by hand: with no env var → `/usr/bin/google-chrome` on this box (the
  ungoogled build is gone after the box replacement); `CTRLNET_CHROME` wins over a bad
  `CHROMIUM_EXECUTABLE`; `CTRLNET_CHROME=/nonexistent` → FileNotFoundError.

## Re-review (run evidence)
- 7 e2e scripts run with no env var, all pass (status_footer, title_merge, v08, imagery,
  profile_mode, measured_panel, dem_less) — before this change every one of them failed on this box
  with the missing `/opt/ungoogled-chromium/chrome`.
- Full pytest: 1358 passed, 3 skipped, 2 xfailed (216.8 s).

## Limits
- Scripts that were never runnable without a seeded server/DB were not all re-run; only the 7 above.
