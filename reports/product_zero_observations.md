# product_zero_observations — projects without (enough) observations load the dashboard

## What
- `webmap/state.py` `ProjectStore.result()`:
  - An `AdjustmentError` (rank deficiency: no observations, missing datum, unconnected points) no longer
    propagates as HTTP 500.
  - It returns a placeholder result: no precision, `summary.analysis_error`, `component_errors.planar`.
  - The message for zero observations: "方案还没有观测……请导入外业观测或添加设计观测", followed by the engine's
    rank diagnostics.
- Reports: `report_content` raises `UnsolvedScenarioError`. `/api/report`, `/api/report.md` and
  `/api/report.docx` return **409** with the reason instead of 500/503.
- Panel:
  - The scenario summary shows an amber notice (`#analysis-notice`) with the reason.
  - The stats show "mp 无法计算" through the existing `component_errors` path.
  - Points are drawn on the map as usual.
- e2e: the reduction project now starts from **points only** (the previous workaround of creating a design
  network first is removed). Checks:
  - The dashboard loads with the notice and 4 points.
  - The report returns 409.
  - The panel import then **adds** the 22 raw observations (`added 22, updated 0`).
  - After reload the notice is gone, the measured adjustment solves (dof 14, σ̂0 0.00097), and errors vs the
    true grid stay ≤ 0.047 mm.
- Tests: `tests/test_zero_observation_project.py`:
  - A zero-observation project:
    - API 200, `n_points` 3, `n_fixed` 2.
    - Report 409.
    - After import plus a new app: the notice is gone, mp > 0, report 200.
  - A single-distance project: "秩亏" diagnostics, not the zero-observation text.
- Docs: `docs/field_io.md`, section "无观测 / 观测不足的工程".

## Numbers
- pytest: 1553 passed, 3 skipped, 2 xfailed.
- e2e: exit 0 (5 projects + Helmert panel).

## Self-review / re-review
- Only `AdjustmentError` is caught. Other exceptions still surface as 500.
- The placeholder is cached per scenario like a real result. `reload()` (after import/reduce) clears it, which
  the test and e2e verify.
- The CLI and engine behaviour is unchanged: `get_or_compute_result` still raises. Only the web layer degrades.
- A real finding while writing the test: with one fixed point plus one direction set, the network is
  legitimately rank deficient (rotation undefined). The notice then shows the engine's diagnosis rather than
  hiding it.
- Reviews are my own self-review and re-review; no independent AI reviewer.
