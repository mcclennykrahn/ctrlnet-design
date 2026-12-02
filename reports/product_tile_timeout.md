# Partial imagery tile timeout

Gap verified in `static/basemaps.js`: the 12-second watchdog reported failure only
when no tile had loaded. If one tile arrived and another request stalled, neither
success nor failure was reported and the dashboard/editor status could stay loading.

The shared watcher now reports a partial timeout when at least one tile arrived.
Both views state the actual loaded count and that other requests remain unfinished;
late completion can still recover to the normal status. Zero-success timeout retains
the existing fallback. A cycle guard prevents a deferred success from the previous
view from overwriting a newly started loading cycle.

Validation:
- Deterministic Node event/timer tests cover partial timeout, late recovery,
  zero-success failure, stale callbacks and cancellation.
- Focused pytest: 15 passed.
- Chromium live imagery e2e: dashboard 12 Esri tiles, editor 15; OSM 12;
  blocked-network fallback and preference reload passed, no page errors.
- Chromium timeout e2e: one synthetic PNG plus held requests on each map;
  both report partial timeout and exactly one loaded tile. These screenshots
  are synthetic failure evidence, not real imagery evidence.
- Independent review: PASS (separate reviewer agent, including browser script).

Evidence: `/workspace/ctrlnet-v08/cn_product_tile_timeout/`.
Full regression result is recorded in that directory's delivery.json.

Scope remains bounded to imagery health reporting. No thesis or topology features
changed. Product roadmap work remains; this does not establish full acceptance.
