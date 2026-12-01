# Review: refreshed demo sample (serving it no longer writes to it)

## Problem
Since 93e9c16, importing the web app doesn't touch `data/sample/demo_project.sqlite`, but *serving* it
did. The committed file was at migration version 0 in rollback-journal mode, with 4 stale result
and 4 stale snapshot caches. The first server start migrated it (audit triggers, `user_version=1`,
WAL), and browsing added caches (results/snapshots 4 → 9 on the dashboard, 12 with reports and the
measured panel), dirtying the tracked binary.

## Change
- `ctrlnet.webmap.sample_cache`: `warm(client)` GETs the 36 read endpoints the dashboard, reports,
  measured panel and compare view use, for the 4 scenarios. `refresh_sample(path)`: warm, WAL checkpoint,
  VACUUM, drop side files; warm again and assert the bytes didn't change.
- `scripts/refresh_demo_sample.py` (rerun whenever engine version or snapshot format changes).
- `data/sample/demo_project.sqlite` refreshed: user_version 1, WAL, 12 results / 12 snapshots, 385024 bytes
  (was 200704), sha256 e1173537ee2a….
- `tests/test_demo_sample_fresh.py`: serves a copy of the committed sample through all 36 endpoints and
  fails if one byte changes (CI catches a stale sample); checks it is migrated and in WAL mode.
- `.gitignore`: `*.sqlite-wal`, `*.sqlite-shm`. Because the sample is now WAL, processes that open it
  leave empty side files beside it. Four helpers that symlink `data/sample/*` into temp dirs
  (`tests/test_measured.py`, `scripts/test_v08_e2e.py`, `scripts/test_v08_robust_e2e.py`,
  `scripts/test_document_alignment_fourth_e2e.py`) now skip them. This was a real failure in the first
  full run (`unable to open database file`).

## Evidence
- Real uvicorn on the tracked file itself, 36 endpoints all 200: sha256 unchanged (e1173537ee2a).
- Twice-served copy byte-identical. A full pytest run leaves the sample unchanged.

## Note for the driver tree
`/workspace/ctrlnet-design` has an uncommitted modified copy of this binary (its own serve-time
churn). It must be discarded (`git checkout -- data/sample/demo_project.sqlite`) before that tree pulls,
or the pull will refuse to overwrite it. I didn't touch the driver tree.
