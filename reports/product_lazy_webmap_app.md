# Review: `import ctrlnet.webmap.app` has no side effects

## Problem
`ctrlnet/webmap/app.py` ended with `app = create_app()`. Any import (tests, scripts, the CLI)
opened `CTRLNET_DB` — by default `data/sample/demo_project.sqlite` — and migrated it (adds
`audit_log`, sets `user_version=1`, switches to WAL), dirtying the committed sample.

## Change
- `app` is now created lazily by a module `__getattr__`: the first `ctrlnet.webmap.app.app`
  access (e.g. `uvicorn ctrlnet.webmap.app:app`) calls `create_app()` once and caches it.
  `create_app()` and every explicit caller are unchanged.
- `tests/test_webmap_import_side_effects.py` (2 tests): importing the module with `CTRLNET_DB`
  pointing at a temp copy leaves its sha256 unchanged and creates no `-wal`; `m.app` is built on
  first access, is the same object on repeat access, and its store path is `CTRLNET_DB`.
- README note.

## Self-review / re-review
- After the full pytest run (1358 passed, 3 skipped, 2 xfailed) `git status` does not list
  `data/sample/demo_project.sqlite` (200704 bytes, unchanged); before the change every run
  dirtied it.
- uvicorn `ctrlnet.webmap.app:app` still serves (the 7 e2e scripts start servers that way).

## Not fixed (deliberately)
- *Serving* the demo DB still writes result/snapshot caches into it: the committed caches are
  stale, so the first serve grows results/snapshots from 4 to 9; later serves add nothing.
  Refreshing the committed sample would remove this, but the driver tree has uncommitted changes
  to the same binary, so committing a new one would conflict. Option left to the owner. The e2e
  scripts use an isolated temp copy.
