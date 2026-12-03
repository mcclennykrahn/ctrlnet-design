/* CTRLNET shared basemap helpers: per-project preference, tile health, offline fallback.
 * Used by the dashboard (app.js) and the editor (thesis.js). No network calls of its own. */
(function (global) {
  "use strict";
  const PREFIX = "ctrlnet:basemap:";
  const TIMEOUT_MS = 12000;

  function storageGet(key) {
    try { return global.localStorage ? global.localStorage.getItem(PREFIX + key) : null; } catch (err) { return null; }
  }
  function storageSet(key, value) {
    try { if (global.localStorage) global.localStorage.setItem(PREFIX + key, String(value)); } catch (err) { /* private mode */ }
  }

  /** Stable per-project scope; falls back to a generic key when the project has no identity. */
  function scopeFor(kind, project) {
    const ident = project && (project.id || project.name || project.project_path);
    return kind + ":" + (ident ? String(ident) : "default");
  }

  function loadPreference(scope) {
    const raw = storageGet(scope);
    if (!raw) return null;
    try {
      const data = JSON.parse(raw);
      return data && typeof data === "object" ? data : null;
    } catch (err) { return null; }
  }

  function savePreference(scope, patch) {
    const current = loadPreference(scope) || {};
    storageSet(scope, JSON.stringify(Object.assign(current, patch)));
  }

  /**
   * Preference stored in the project file wins over the browser's localStorage copy.
   * Returns a merged object (file keys override local ones).
   */
  function mergePreference(local, file) {
    return Object.assign({}, local || {}, file && typeof file === "object" ? file : {});
  }

  /**
   * Persist a preference patch to localStorage at once and to the project file via ``PUT url``
   * (debounced). ``onResult(ok, message)`` reports the server outcome.
   */
  function makePersister(scope, url, onResult) {
    let timer = null, pending = {};
    return function persist(patch) {
      savePreference(scope, patch);
      Object.assign(pending, patch);
      if (timer) global.clearTimeout(timer);
      timer = global.setTimeout(async () => {
        const body = pending; pending = {}; timer = null;
        try {
          const response = await global.fetch(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
          if (!response.ok) throw new Error("HTTP " + response.status);
          if (onResult) onResult(true, "");
        } catch (err) { if (onResult) onResult(false, err.message); }
      }, 350);
    };
  }

  // Small orthophotos can have no visible pixels at low zooms.
  // Let those requests report missing coverage without expanding the whole viewport
  // into a potentially huge grid at the cache's first stored level.
  function mbtilesMinNativeZoom(metadata) {
    return metadata["ctrlnet:zoom_selection"] === "auto-native" ? 0 :
      Number(metadata["ctrlnet:requested_minzoom"] ?? metadata.minzoom ?? 0);
  }

  /** MBTiles "bounds" metadata -> [west, south, east, north] or null. */
  function parseBounds(text) {
    const b = String(text || "").split(",").map(Number);
    return b.length === 4 && b.every(Number.isFinite) && b[0] < b[2] && b[1] < b[3] ? b : null;
  }

  /** First local MBTiles resource that covers (intersects) the view, as "mbtiles:<name>". */
  function pickOfflineFallback(resources, viewBounds) {
    for (const resource of resources || []) {
      const b = parseBounds(resource.metadata && resource.metadata.bounds);
      if (!b || !viewBounds) continue;
      const coverage = global.L.latLngBounds([[b[1], b[0]], [b[3], b[2]]]);
      if (coverage.intersects(viewBounds)) return "mbtiles:" + resource.name;
    }
    return "offline";
  }

  /**
   * Watch a Leaflet tile layer and report honestly whether tiles actually arrived.
   * Callbacks: onLoading(), onOk(stats), onPartial(stats), onFail(reason, stats).
   * A cycle ends on Leaflet's "load" event (fires once every requested tile has
   * either loaded or errored) or after TIMEOUT_MS, including partially stalled requests.
   */
  function watchTiles(layer, callbacks, timeoutMs) {
    const cb = callbacks || {};
    const limit = timeoutMs || TIMEOUT_MS;
    const stats = { loaded: 0, errors: 0, total: 0 };
    let timer = null, active = true, cycle = 0;
    function arm() {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (!active) return;
        const snapshot = Object.assign({}, stats, {timedOut: true});
        if (snapshot.loaded === 0) cb.onFail && cb.onFail(Math.round(limit / 1000) + "秒超时，未收到瓦片", snapshot);
        else cb.onPartial && cb.onPartial(snapshot);
      }, limit);
    }
    function reset() { cycle++; stats.loaded = 0; stats.errors = 0; stats.total = 0; arm(); cb.onLoading && cb.onLoading(); }
    const handlers = {
      loading: () => { if (active) reset(); },
      tileload: () => { if (active) { stats.loaded++; stats.total++; } },
      tileerror: () => { if (active) { stats.errors++; stats.total++; } },
      load: () => {
        if (!active) return;
        clearTimeout(timer);
        const snapshot = Object.assign({}, stats);
        const completedCycle = cycle;
        // Defer: Leaflet still touches layer._map right after firing "load", so a
        // callback that removes the layer (fallback) must not run synchronously.
        setTimeout(() => { if (active && completedCycle === cycle) settle(snapshot); }, 0);
      },
    };
    function settle(stats) {
      if (stats.loaded === 0) cb.onFail && cb.onFail(stats.errors ? "全部 " + stats.errors + " 个瓦片请求失败" : "当前视窗没有瓦片", stats);
      else if (stats.errors) cb.onPartial && cb.onPartial(stats);
      else cb.onOk && cb.onOk(stats);
    }
    layer.on(handlers);
    arm();
    return { stats: stats, cancel() { active = false; clearTimeout(timer); layer.off(handlers); } };
  }

  /** Render the licence / terms note for a source into `node` using text nodes only. */
  function renderLicence(node, source) {
    if (!node) return;
    node.textContent = "";
    if (!source || !source.licence_note) { node.hidden = true; return; }
    node.hidden = false;
    node.append(document.createTextNode("许可：" + source.licence_note + " "));
    if (source.terms_url && /^https:\/\//.test(source.terms_url)) {
      const link = document.createElement("a");
      link.href = source.terms_url; link.target = "_blank"; link.rel = "noopener noreferrer";
      link.textContent = "使用条款";
      node.append(link);
    }
  }

  global.CtrlnetBasemaps = {
    PREFIX, TIMEOUT_MS, scopeFor, loadPreference, savePreference, mergePreference, makePersister, mbtilesMinNativeZoom, parseBounds,
    pickOfflineFallback, watchTiles, renderLicence,
  };
})(window);
