# Slice: neutral geodesy module + GitHub Actions CI

Commits: `Move ellipsoid, Gauss-Krueger and geodesic code into neutral ctrlnet.geodesy` and
`Add GitHub Actions CI (...) and ctrlnet --version`.

## What changed

- `src/ctrlnet/geodesy.py` (new, 445 lines): `Ellipsoid`, ellipsoid table, Gauss-Krüger
  forward/inverse (Krüger n-series), `central_meridian`, `geodesic_inverse`,
  `compare_geodesic_and_plane`, moved verbatim out of `thesis.py`.
- `thesis.py` re-exports every moved name (old `from ctrlnet.thesis import gauss_forward`
  still works and returns the *same* objects, which a test checks).
- Core modules now import `geodesy`, not `thesis`: `projection.py`, `webmap/app.py`
  (`geographic_layers`), `webmap/thesis_web.py` (Gauss only), `ctrlnet/__init__.py`,
  `scripts/run_projection_demo.py` (output regenerated: identical apart from the timestamp).
- `tests/test_geodesy.py`: re-export identity, Gauss round-trip (3°/6°, CGCS2000/WGS84, both
  hemispheres), an AST guard that 14 core modules (geodesy, projection, model, design, precision,
  reliability, robust, measured, fieldio, store, datum, leveling, gnss, adjustment) do not import
  `thesis`, `ctrlnet --version`, and pyproject version == `__version__`.
- `ci/github-actions-ci.yml` (to be copied to `.github/workflows/ci.yml`; the push token lacks GitHub's
  `workflow` scope, so GitHub rejected the file at `.github/workflows/`): ruff (E9/F63/F7/F82 on src+tests), pytest on 3.10–3.13 with
  `.[test,webmap]` + ezdxf, a guard that tests leave `data/sample/demo_project.sqlite`
  unchanged, wheel build + clean install smoke, and a manual (`workflow_dispatch`, `e2e=true`)
  Chromium job running the measured-panel, field-IO and basemap-persistence e2e scripts.
- `ctrlnet --version` prints `ctrlnet 0.8.0`.
- `tests/test_benchmark_smoke.py` spawned `ROOT/.venv/bin/python`; now `sys.executable`
  (found by the clean-clone 3.10 run, where no `.venv` exists).
- `tests/test_leveling.py`: missing `from typing import Any` (ruff F821).

## Verification (real runs on the 云电脑)

- Worktree, Python 3.13: full pytest (numbers in the delivery record `pytest.txt`).
- Fresh `git clone` + uv Python 3.10.22 venv + `pip install -e .[test,webmap]`: 1338 passed,
  1 failed (the `.venv` path above, then fixed: 3/3 in that file pass on 3.10), 3 skipped
  (ezdxf / pandoc / pyproj absent), 2 xfailed. The clone's tracked files were unchanged
  afterwards.
- `uv build` → `ctrlnet-0.8.0-py3-none-any.whl`; wheel contains `webmap/static/basemaps.js`;
  installed in a clean 3.12 venv, `ctrlnet --version` and imports of geodesy/fieldio/measured work.
- `ruff 0.17.6 check --select E9,F63,F7,F82 src tests`: clean. `scripts/` is excluded because
  `scripts/benchmark.py` gives F821 false positives (lambdas + `del`).

## Not verified

- The workflow has **not run on GitHub yet**. 3.11 and 3.12 were not run locally (3.10 and 3.13 bracket them).
  The e2e job's `playwright install --with-deps` path is untested here; locally the e2e scripts use
  `/opt/ungoogled-chromium/chrome`.
- `test_benchmark_smoke` asserts < 10 s wall time; it may be flaky on slow runners.
- The thesis web editor (`thesis_web.py`) still imports thesis-specific grading/topology helpers;
  that is intended (it is the thesis editor). `scenario_tree`/`project_bridge` decoupling is the next slice.

## Review

Self-review: read the full diff of both commits; checked no behaviour change (moved code is
byte-identical apart from the module docstring/`__all__`). Re-review found the hard-coded `.venv`
interpreter path in the benchmark smoke test (a CI blocker) and the stale demo-script import;
both fixed and folded into the commits before push.
