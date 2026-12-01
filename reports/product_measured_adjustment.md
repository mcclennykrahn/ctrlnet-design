# Product P1 slice: measured adjustment + blunder detection in the project path — review note

Scope: new `ctrlnet.measured` builds an observation dataset from a scenario's stored values
(distance `value_m`, angle/direction `value_deg`/`value_rad`), runs the existing
`ctrlnet.robust` Gauss-Newton LS from the stored coordinates, chi-square global test,
data snooping (Baarda w / Pope tau) and optional IGG-III/Huber; results cached by input
hash. Wired into `ctrlnet adjust --measured [--test --alpha --robust --format md]`,
`GET /api/adjust/measured` (json|md) and a dashboard panel; Markdown report.
Docs: `docs/measured_adjustment.md`.

Evidence: `tests/test_measured.py` (9) — synthetic network, 6 points (2 fixed), 12 distances
+ 7 angles, approximate coordinates 0.5 m off, one 80 mm blunder on d3: initial global test
rejects, w-snooping removes exactly d3, final global test passes, coordinates within 10 mm of
truth; clean data removes nothing; missing/invalid/unsupported inputs listed together;
zero-redundancy output JSON-safe. Chromium `scripts/test_measured_panel_e2e.py` PASS on the
demo project (76 observations).

Self-review (Grok Bot):
- First pass findings, fixed: undefined statistics (dof=0, tau with sigma0=0) produced NaN,
  which the store/JSON reject -> converted to null; non-ASCII scenario ids in the download
  header -> sanitized; CLI lacked handling of singular normal equations -> exit 2 with message.
- Honest limits recorded: validation is synthetic only (no textbook dataset reproduced yet);
  GNSS baselines/coordinate constraints not supported in measured mode; demo project values
  are coordinate-derived so residuals are ~0 — UI and report warn about it; the engine's tau
  critical value is a Student-t quantile (conservative vs Pope's tau distribution; at
  alpha=0.001 it misses the test blunder, at 0.01 it finds it) — engine fix left for a later round.
- Security: panel renders via textContent; API params validated by pattern/range.
Re-review: PASS.
