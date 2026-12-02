/* CTRLNET project imagery sources: user XYZ templates and WMTS (GetCapabilities), shared by the dashboard
 * and the neutral editor. All DOM is built with textContent and createElement (never markup built from data). Keys typed here are
 * sent once to the server (held in its memory only) and cleared from the form; they are never stored by the page. */
(function (global) {
  "use strict";

  function el(tag, props, children) {
    const node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (key) {
      if (key === "text") node.textContent = props[key];
      else if (key === "class") node.className = props[key];
      else if (key === "dataset") Object.assign(node.dataset, props[key]);
      else if (key === "value" && node.tagName === "INPUT") { node.value = props[key]; node.defaultValue = String(props[key]); }  // form.reset() keeps it
      else if (key === "checked") { node.checked = !!props[key]; node.defaultChecked = !!props[key]; }
      else if (key in node) node[key] = props[key];
      else node.setAttribute(key, props[key]);
    });
    (children || []).forEach(function (child) { if (child) node.append(child); });
    return node;
  }
  function field(label, input, hint) {
    const wrap = el("label", {class: "ts-field"}, [el("span", {text: label}), input]);
    if (hint) wrap.title = hint;
    return wrap;
  }
  function check(label, checked, hint) {
    const input = el("input", {type: "checkbox", checked: !!checked});
    const wrap = el("label", {class: "ts-check"}, [input, el("span", {text: " " + label})]);
    if (hint) wrap.title = hint;
    return {input: input, node: wrap};
  }
  function slug(text) {
    const s = String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 28);
    return /^[a-z0-9]/.test(s) ? s : "";
  }
  async function api(url, options) {
    const opts = Object.assign({headers: {}}, options || {});
    if (opts.body && typeof opts.body !== "string") { opts.body = JSON.stringify(opts.body); opts.headers["Content-Type"] = "application/json"; }
    const response = await global.fetch(url, opts);
    let data = null;
    try { data = await response.json(); } catch (err) { data = null; }
    if (!response.ok) {
      const detail = data && data.detail;
      throw new Error(typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(function (d) { return d.msg; }).join("；") : "HTTP " + response.status);
    }
    return data;
  }

  function mount(root, cfg) {
    const base = cfg.base;
    let sources = [];
    let caps = null;
    const status = el("div", {class: "ts-status", role: "status", "aria-live": "polite"});
    const list = el("ul", {class: "ts-list"});
    const title = el("summary", {text: "影像来源 · XYZ / WMTS"});
    function say(text, bad) { status.textContent = text; status.classList.toggle("ts-bad", !!bad); }
    function changed() { if (cfg.onChange) cfg.onChange(sources); }

    function setSources(items) {
      sources = items || [];
      title.textContent = "影像来源 · XYZ / WMTS（" + sources.length + "）";
      list.textContent = "";
      if (!sources.length) list.append(el("li", {class: "ts-empty", text: "还没有自定义来源。内置的 Esri / OSM 仍在底图下拉里。"}));
      sources.forEach(function (source) { list.append(row(source)); });
    }
    async function reload(silent) {
      const data = await api(base + "/sources");
      setSources(data.sources);
      if (!silent) changed();
      return data;
    }

    function row(source) {
      const li = el("li", {class: "ts-row", dataset: {id: source.id}});
      li.append(el("strong", {text: source.label}), el("span", {class: "ts-id", text: " [" + source.id + "]"}));
      const meta = [source.type_detail, source.crs, "z" + source.minNativeZoom + "–" + source.maxNativeZoom];
      if (source.needs_key) meta.push(source.key_state === "set" ? "密钥：已就绪" : "密钥：未设置");
      meta.push(source.allow_cache ? "缓存：允许" : "缓存：否", source.allow_offline_export ? "离线导出：允许" : "离线导出：未授权", source.allow_report ? "报告底图：可" : "报告底图：否");
      li.append(el("div", {class: "ts-meta", text: meta.join(" · ")}));
      li.append(el("div", {class: "ts-attr", text: "署名：" + source.attribution.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&").replace(/&quot;/g, "\"").replace(/&#x27;/g, "'")}));
      const actions = el("div", {class: "ts-actions"});
      actions.append(el("button", {type: "button", text: "探测", title: "取一块试验瓦片并归因失败原因", onclick: async function () {
        say("正在探测 " + source.label + "…");
        try {
          const r = await api(base + "/sources/" + encodeURIComponent(source.id) + "/probe", {method: "POST", body: {}});
          if (r.ok) say(source.label + "：探测成功 · z" + r.z + " · " + r.bytes + " 字节 · " + r.ms + " ms");
          else say(source.label + "：" + r.failure.message + "（" + r.failure.code + "）", true);
        } catch (err) { say(err.message, true); }
      }}));
      if (source.needs_key) {
        const key = el("input", {type: "password", autocomplete: "off", placeholder: "密钥（只放服务端内存）", class: "ts-key", "aria-label": "密钥 " + source.label});
        actions.append(key, el("button", {type: "button", text: "设置密钥", onclick: async function () {
          try {
            const r = await api(base + "/sources/" + encodeURIComponent(source.id) + "/key", {method: "PUT", body: {key: key.value}});
            key.value = "";
            say(source.label + "：密钥" + (r.key_state === "set" ? "已设置（仅服务端内存，重启后需重新输入）" : "已清除"));
            await reload();
          } catch (err) { say(err.message, true); }
        }}));
      }
      if (cfg.exportable !== false && source.allow_offline_export) actions.append(exportBox(source));
      actions.append(el("button", {type: "button", class: "ts-danger", text: "删除", onclick: async function () {
        if (!global.confirm("删除来源 " + source.label + "？（不影响已导出的 MBTiles）")) return;
        try { await api(base + "/sources/" + encodeURIComponent(source.id), {method: "DELETE"}); say("已删除 " + source.label); await reload(); } catch (err) { say(err.message, true); }
      }}));
      li.append(actions);
      return li;
    }

    function exportBox(source) {
      const z0 = el("input", {type: "number", min: source.minNativeZoom, max: source.maxNativeZoom, value: Math.min(source.maxNativeZoom, 14), class: "ts-num", "aria-label": "起始缩放"});
      const z1 = el("input", {type: "number", min: source.minNativeZoom, max: source.maxNativeZoom, value: Math.min(source.maxNativeZoom, 15), class: "ts-num", "aria-label": "结束缩放"});
      const button = el("button", {type: "button", text: "导出当前视野", title: "把当前地图视野 × 所选缩放导出为小块离线 MBTiles（上限 500 块，礼貌限速）", onclick: async function () {
        const bounds = cfg.getBounds && cfg.getBounds();
        if (!bounds) { say("先切换到一个影像底图，让地图出现并移到测区，再导出当前视野", true); return; }
        const lo = Math.min(Number(z0.value), Number(z1.value)), hi = Math.max(Number(z0.value), Number(z1.value));
        const zooms = []; for (let z = lo; z <= hi; z++) zooms.push(z);
        button.disabled = true; say("正在导出 " + source.label + "…（按来源条款小范围缓存；请稍候）");
        try {
          const r = await api(base + "/sources/" + encodeURIComponent(source.id) + "/export", {method: "POST", body: {bounds: bounds, zooms: zooms, max_tiles: 500}});
          say("已导出 " + r.name + ".mbtiles：" + r.tiles + " 块（失败 " + r.failed + "）；刷新页面后在“离线 MBTiles”里选择");
          if (cfg.onExported) cfg.onExported(r);
        } catch (err) { say(err.message, true); } finally { button.disabled = false; }
      }});
      return el("span", {class: "ts-export"}, [el("span", {text: " 缩放 "}), z0, el("span", {text: "–"}), z1, button]);
    }

    function commonFlags(defaults) {
      const cache = check("允许磁盘缓存", false, "仅当来源条款允许缓存时勾选；默认不缓存");
      const exp = check("允许导出离线 MBTiles", false, "仅当来源条款允许离线副本时勾选");
      const rep = check("可用作报告底图", true);
      const priv = check("允许本机/内网地址", !!(defaults && defaults.priv), "默认拒绝（防 SSRF）；仅在自己的内网瓦片服务上开启");
      return {cache: cache, exp: exp, rep: rep, priv: priv, node: el("div", {class: "ts-flags"}, [cache.node, exp.node, rep.node, priv.node])};
    }
    function flagsBody(f) {
      return {allow_cache: f.cache.input.checked, allow_offline_export: f.exp.input.checked, allow_report: f.rep.input.checked, allow_private_network: f.priv.input.checked};
    }

    // ---- XYZ form ----
    function xyzForm() {
      const label = el("input", {type: "text", maxLength: 80, placeholder: "例如 县域正射影像"});
      const id = el("input", {type: "text", maxLength: 32, placeholder: "小写字母/数字/-/_"});
      const url = el("input", {type: "url", placeholder: "https://…/{z}/{x}/{y}.png（可含 {s}、{-y}）", class: "ts-wide"});
      const attribution = el("input", {type: "text", maxLength: 300, placeholder: "来源要求的版权/署名（必填）", class: "ts-wide"});
      const terms = el("input", {type: "url", placeholder: "条款链接（可选）", class: "ts-wide"});
      const minZ = el("input", {type: "number", min: 0, max: 24, value: 0, class: "ts-num"});
      const maxZ = el("input", {type: "number", min: 0, max: 24, value: 18, class: "ts-num"});
      const size = el("select", {}, [new Option("256 px", "256"), new Option("512 px（服务端切成 256）", "512")]);
      const tiling = el("select", {}, [new Option("Web 墨卡托 (EPSG:3857)", "mercator"), new Option("经纬度 2:1 金字塔（CGCS2000 / WGS84，天地图 c 风格；服务端重采样）", "geographic")]);
      const subs = el("input", {type: "text", maxLength: 10, placeholder: "{s} 子域，如 0123", class: "ts-num"});
      const keyParam = el("input", {type: "text", maxLength: 32, placeholder: "密钥参数名，如 tk", class: "ts-num"});
      const keyValue = el("input", {type: "password", autocomplete: "off", placeholder: "密钥值（只放服务端内存）", class: "ts-key"});
      const timeout = el("input", {type: "number", min: 1, max: 60, value: 10, class: "ts-num"});
      const flags = commonFlags();
      label.addEventListener("input", function () { if (!id.dataset.touched) id.value = slug(label.value); });
      id.addEventListener("input", function () { id.dataset.touched = "1"; });
      const form = el("form", {class: "ts-form-body"}, [
        field("名称", label), field("id", id), field("URL 模板", url), field("署名（必填）", attribution), field("条款链接", terms),
        el("div", {class: "ts-line"}, [field("最小缩放", minZ), field("最大缩放", maxZ), field("超时 s", timeout)]),
        field("瓦片大小", size), field("坐标系", tiling),
        el("div", {class: "ts-line"}, [field("子域", subs), field("密钥参数", keyParam), field("密钥值", keyValue)]),
        flags.node,
        el("button", {type: "submit", text: "添加 XYZ 来源"}),
      ]);
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        const body = Object.assign({type: "xyz", id: id.value.trim(), label: label.value.trim(), url: url.value.trim(), attribution: attribution.value.trim(),
          terms_url: terms.value.trim(), minZoom: Number(minZ.value), maxZoom: Number(maxZ.value), timeout_s: Number(timeout.value), tileSize: Number(size.value), tiling: tiling.value}, flagsBody(flags));
        if (subs.value.trim()) body.subdomains = subs.value.trim();
        if (keyParam.value.trim()) body.key = {param: keyParam.value.trim()};
        if (keyValue.value) { body.key_value = keyValue.value; if (!body.key) body.key = {param: "key"}; }
        try {
          await api(base + "/sources", {method: "POST", body: body});
          form.reset(); delete id.dataset.touched;  // the key value is gone from the page as well
          say("已添加 " + body.label + "；可点“探测”确认能取到瓦片");
          await reload();
        } catch (err) { say(err.message, true); }
      });
      return el("details", {class: "ts-form"}, [el("summary", {text: "添加 XYZ 模板"}), form]);
    }

    // ---- WMTS form ----
    function wmtsForm() {
      const url = el("input", {type: "url", placeholder: "https://…/wmts?SERVICE=WMTS&REQUEST=GetCapabilities", class: "ts-wide"});
      const keyParam = el("input", {type: "text", maxLength: 32, placeholder: "密钥参数名，如 tk", class: "ts-num"});
      const keyValue = el("input", {type: "password", autocomplete: "off", placeholder: "密钥值（只放服务端内存）", class: "ts-key"});
      const priv = check("允许本机/内网地址", false, "默认拒绝（防 SSRF）");
      const load = el("button", {type: "button", text: "读取 GetCapabilities"});
      const result = el("div", {class: "ts-caps", hidden: true});
      const layerSel = el("select"), styleSel = el("select"), tmsSel = el("select"), fmtSel = el("select");
      const modeSel = el("select", {}, [new Option("KVP（查询参数）", "kvp"), new Option("RESTful（URL 模板）", "rest")]);
      const label = el("input", {type: "text", maxLength: 80}), id = el("input", {type: "text", maxLength: 32});
      const attribution = el("input", {type: "text", maxLength: 300, class: "ts-wide", placeholder: "来源要求的版权/署名（必填；已按服务提供者预填）"});
      const flags = commonFlags();
      const info = el("div", {class: "ts-caps-info"});
      const add = el("button", {type: "button", text: "添加 WMTS 来源"});
      result.append(info, field("图层", layerSel), field("样式", styleSel), field("矩阵集", tmsSel), field("格式", fmtSel), field("GetTile 方式", modeSel),
        field("名称", label), field("id", id), field("署名（必填）", attribution), flags.node, add);

      function layer() { return caps && caps.layers.find(function (l) { return l.identifier === layerSel.value; }); }
      function fillLayer() {
        const l = layer(); if (!l) return;
        styleSel.textContent = ""; (l.styles.length ? l.styles : [{id: "default", default: true}]).forEach(function (s) { const o = new Option(s.title || s.id, s.id); o.selected = !!s.default; styleSel.append(o); });
        tmsSel.textContent = "";
        let picked = false;
        l.tile_matrix_sets.forEach(function (name) {
          const t = caps.tile_matrix_sets[name] || {supported: false, reason: "未知矩阵集"};
          const o = new Option((t.supported ? "✓ " : "✗ ") + name + "（" + (t.crs || t.supported_crs || "?") + "，" + t.n_levels + " 级）", name);
          o.disabled = !t.supported; o.title = t.reason;
          if (t.supported && !picked) { o.selected = true; picked = true; }
          tmsSel.append(o);
        });
        fmtSel.textContent = ""; (l.formats.length ? l.formats : ["image/png"]).forEach(function (f) { fmtSel.append(new Option(f, f)); });
        label.value = l.title || l.identifier; if (!id.dataset.touched) id.value = slug(l.identifier);
        modeSel.querySelector("option[value=rest]").disabled = !l.resource_urls.length;
        if (!l.resource_urls.length || (caps.encodings.indexOf("KVP") >= 0 && !l.resource_urls.length)) modeSel.value = "kvp";
        if (!picked) say("该图层没有可用的矩阵集（见下拉里的原因）：目前支持 EPSG:3857 与地理坐标 4326/4490（CGCS2000）；投影坐标矩阵集（高斯-克吕格、UTM 等）不能叠到网页墨卡托底图", true);
      }
      id.addEventListener("input", function () { id.dataset.touched = "1"; });
      layerSel.addEventListener("change", fillLayer);
      load.addEventListener("click", async function () {
        say("正在读取 Capabilities…"); caps = null; result.hidden = true;
        try {
          const body = {url: url.value.trim(), allow_private_network: priv.input.checked};
          if (keyParam.value.trim()) body.key_param = keyParam.value.trim();
          if (keyValue.value) body.key = keyValue.value;
          caps = await api(base + "/wmts/capabilities", {method: "POST", body: body});
          layerSel.textContent = ""; caps.layers.forEach(function (l) { layerSel.append(new Option(l.identifier + (l.title && l.title !== l.identifier ? " — " + l.title : ""), l.identifier)); });
          if (!caps.layers.length) { say("Capabilities 里没有图层", true); return; }
          info.textContent = "服务：" + (caps.title || "—") + "；提供者：" + (caps.provider || "—") + (caps.fees ? "；费用：" + caps.fees : "") + (caps.access_constraints ? "；使用限制：" + caps.access_constraints : "") + "。请按其条款填署名并核对缓存/导出授权。";
          attribution.value = caps.provider || caps.title || "";
          fillLayer(); result.hidden = false;
          say("读取成功：" + caps.layers.length + " 个图层、" + Object.keys(caps.tile_matrix_sets).length + " 个矩阵集");
        } catch (err) { say(err.message, true); }
      });
      add.addEventListener("click", async function () {
        const body = Object.assign({url: url.value.trim(), allow_private_network: priv.input.checked, layer: layerSel.value, style: styleSel.value, tile_matrix_set: tmsSel.value,
          format: fmtSel.value, mode: modeSel.value, id: id.value.trim(), label: label.value.trim(), attribution: attribution.value.trim()}, flagsBody(flags));
        body.allow_private_network = priv.input.checked || flags.priv.input.checked;
        if (keyParam.value.trim()) body.key_param = keyParam.value.trim();
        if (keyValue.value) body.key = keyValue.value;
        try {
          await api(base + "/wmts/source", {method: "POST", body: body});
          keyValue.value = "";
          say("已添加 " + body.label + "；可点“探测”确认能取到瓦片");
          await reload();
        } catch (err) { say(err.message, true); }
      });
      const head = el("div", {class: "ts-form-body"}, [field("Capabilities 地址", url), el("div", {class: "ts-line"}, [field("密钥参数", keyParam), field("密钥值", keyValue)]), priv.node, load, result]);
      return el("details", {class: "ts-form"}, [el("summary", {text: "添加 WMTS（读取 GetCapabilities）"}), head]);
    }

    root.textContent = "";
    const panel = el("details", {class: "ts-panel"}, [title,
      el("p", {class: "ts-note", text: "来源保存在工程里（不含密钥）。瓦片由本机服务端中转；密钥只在服务端环境变量/内存里，不进入页面、工程文件、报告、日志或导出；署名按来源要求显示。"}),
      list, xyzForm(), wmtsForm(), status]);
    root.append(panel);
    if (cfg.initial) setSources(cfg.initial.sources || cfg.initial);
    else reload(true).catch(function (err) { say(err.message, true); });
    return {reload: reload, setSources: setSources, sources: function () { return sources; }};
  }

  global.CtrlnetTileSources = {mount: mount, slug: slug};
})(window);
