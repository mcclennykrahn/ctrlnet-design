"""Run the shared browser helper with deterministic Leaflet events and timers."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_tile_health_stalls_recovery_cancel_and_new_cycle():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for shared JavaScript helper regression')
    helper = Path(__file__).resolve().parents[1] / 'src/ctrlnet/webmap/static/basemaps.js'
    script = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
let timers = new Map(), next = 0;
global.window = global;
global.setTimeout = fn => { timers.set(++next, fn); return next; };
global.clearTimeout = id => timers.delete(id);
eval(fs.readFileSync(process.argv[1], 'utf8'));
function flush() { const batch = [...timers.values()]; timers.clear(); batch.forEach(fn => fn()); }
function setup() {
  let handlers, events = [];
  const layer = {on(h) { handlers = h; }, off(h) { assert.equal(h, handlers); }};
  const watcher = CtrlnetBasemaps.watchTiles(layer, {
    onLoading: () => events.push(['loading']),
    onOk: s => events.push(['ok', s]),
    onPartial: s => events.push(['partial', s]),
    onFail: (r,s) => events.push(['fail', s]),
  }, 100);
  return {handlers, events, watcher};
}
let x = setup();
x.handlers.loading(); x.handlers.tileload(); flush();
assert.equal(x.events.at(-1)[0], 'partial');
assert.deepEqual(x.events.at(-1)[1], {loaded:1, errors:0, total:1, timedOut:true});
x.handlers.tileload(); x.handlers.load(); flush();
assert.equal(x.events.at(-1)[0], 'ok');
x.watcher.cancel();
x = setup(); x.handlers.loading(); x.handlers.tileerror(); flush();
assert.equal(x.events.at(-1)[0], 'fail');
x.watcher.cancel();
x = setup(); x.handlers.tileload(); x.handlers.load();
x.handlers.loading(); flush();
assert.equal(x.events.at(-1)[0], 'fail'); // old deferred success must not win
assert(!x.events.some(e => e[0] === 'ok'));
x.watcher.cancel();
x = setup(); x.handlers.tileload(); x.handlers.load(); x.watcher.cancel(); flush();
assert.equal(x.events.length, 0);
'''
    subprocess.run([node, '-e', script, str(helper)], check=True, capture_output=True, text=True)
