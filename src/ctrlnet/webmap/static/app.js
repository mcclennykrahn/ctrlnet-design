/* CTRLNET 本地网页地图：默认离线 DEM，可选公开 XYZ。 */
(function () {
  "use strict";

  const state = {
    project: null,
    layers: null,
    registration: null,
    groups: {},
    profilePoints: [],
    tempLayer: null,
    profileLayer: null,
    lastProfile: null,
    controlsBound: false,
    togglesBound: false,
    scenarios: [],
    selectedScenario: null,
  };

  const map = L.map("map", {
    crs: L.CRS.Simple,
    minZoom: -5,
    maxZoom: 7,
    zoomControl: false,
    attributionControl: false,
    preferCanvas: false,
  });
  L.control.zoom({ position: "bottomright" }).addTo(map);

  function makePane(name, zIndex) {
    const pane = map.createPane(name);
    pane.style.zIndex = String(zIndex);
    return pane;
  }
  ["hillshadePane", "scanPane", "contourPane", "ellipsePane", "obsPane", "pointPane", "gcpPane", "profilePane"].forEach(
    function (name, index) {
      makePane(name, 210 + index * 10);
    }
  );
  const profilePane = map.getPane("profilePane");
  if (profilePane) profilePane.style.pointerEvents = "none";

  function fmt(value, digits) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: digits === undefined ? 2 : digits,
      maximumFractionDigits: digits === undefined ? 2 : digits,
    });
  }
  // whole-baseline q-dimensional test (Teunissen, Network quality control, eq. 3.51–3.65): summary line and row tooltip
  function jointSummary(rb) {
    const j = rb && rb.joint_summary;
    if (!j) return null;
    const bad = (j.flagged || []);
    const mdb = j.max_mdb === null || j.max_mdb === undefined ? "∞" : fmt(j.max_mdb, 1) + " " + (j.max_mdb_unit || "mm");
    return {text: "q 维 T_q（α=" + fmt(j.alpha, 4) + "）：" + (j.has_statistic ? (bad.length ? "超限 " + bad.join("、") : "全部通过") : "未计算统计量") +
      "；最弱方向最大 MDB " + mdb + "（" + j.n_tested + " 条基线）" +
      (j.has_f_test ? "；σ0 未知的 F 检验：" + ((j.f_flagged || []).length ? "超限 " + j.f_flagged.join("、") : "全部通过") : ""),
      cls: (bad.length || (j.f_flagged || []).length) ? "fail" : ""};
  }
  function jointTip(o) {
    const j = o && o.joint;
    if (!j || j.critical_value === null || j.critical_value === undefined) return "";
    const u = " " + (j.unit || "mm");
    return "整条基线联合检验 q=" + j.q_eff + "：T_q=" + fmt(j.statistic, 2) + "，χ²临界值 " + fmt(j.critical_value, 2) + "，λ0=" + fmt(j.lambda0, 2) +
      "；MDB 最强方向 " + fmt(j.mdb_min, 1) + u + "，最弱方向 " + (j.mdb_max === null ? "∞" : fmt(j.mdb_max, 1) + u) +
      (j.f_test ? "；σ0 未知的 F 检验：F=" + fmt(j.f_test.statistic, 2) + "（" + j.f_test.df1 + "," + j.f_test.df2 + "），临界值 " +
        fmt(j.f_test.critical_value, 2) + (j.f_test.flagged ? "，超限" : "，通过") : "");
  }
  function fmtInt(value) {
    if (value === null || value === undefined) return "—";
    return Number(value).toLocaleString("zh-CN");
  }
  function esc(text) {
    return String(text === null || text === undefined ? "" : text).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }
  async function getJSON(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const body = await response.json();
        detail = body.detail || detail;
      } catch (err) { /* ignore */ }
      throw new Error(url + " → " + response.status + " " + detail);
    }
    return response.json();
  }

  function showError(message) {
    const banner = document.getElementById("error-banner");
    banner.textContent = message;
    banner.hidden = false;
    window.setTimeout(function () { banner.hidden = true; }, 12000);
  }

  function setInspector(html) {
    const node = document.getElementById("inspector");
    node.classList.remove("muted");
    node.innerHTML = html;
  }

  const inspectorGuidance = document.getElementById("inspector").innerHTML;

  function resetInspector() {
    const node = document.getElementById("inspector");
    node.classList.add("muted");
    node.innerHTML = inspectorGuidance;
  }

  function renderTopStats(summary, scenario) {
    const stats = [
      [summary.n_points, "控制点"],
      [summary.n_observations, "设计观测"],
      ...precisionStats(summary),
      [summary.min_r === null || summary.min_r === undefined ? "—" : fmt(summary.min_r, 3), "最小 r_i"],
    ];
    document.getElementById("top-stats").innerHTML = stats
      .map(function (item) {
        return '<div class="stat"><b>' + esc(item[0]) + "</b><span>" + esc(item[1]) + "</span></div>";
      })
      .join("");
    const dem = summary.dem || {};
    const shape = (dem.shape || []).join("×");
    const resolution = dem.resolution_m ? dem.resolution_m[0] : null;
    document.getElementById("project-sub").textContent =
      (summary.name || "CTRLNET") + " · " + (scenario ? scenario.name : "") +
      " · CRS " + (summary.crs || "—") + (dem.available === false ? " · 无 DEM" : " · DEM " + shape +
      (resolution === null ? "" : " @ " + fmt(resolution, 0) + " m"));
    const scale = document.getElementById("status-scale");
    if (scale) scale.textContent = "CRS " + (summary.crs || "—") + " · 单位 m";
    if (window.ctrlnetRefreshCrs) window.ctrlnetRefreshCrs(summary.crs);
    const attrib = document.querySelector("#statusbar .status-attrib");
    if (attrib) attrib.textContent = dem.available === false ? "无 DEM（仅控制网）" : (dem.source ? "DEM: " + dem.source : attrib.textContent);
    renderScenarioMeta(summary, scenario);
  }

  function renderScenarioMeta(summary, scenario) {
    const node = document.getElementById("scenario-meta");
    if (!node) return;
    const parent = scenario && scenario.parent_id ? scenario.parent_id : "—";
    const hash = summary.snapshot_hash ? String(summary.snapshot_hash).slice(0, 12) + "…" : "—";
    const measures = [
      ["观测", fmtInt(summary.n_observations)],
      ["点数", fmtInt(summary.n_points)],
      ["固定", fmtInt(summary.n_fixed)],
      ...precisionStats(summary).map(([v, label]) => [label.replace("最大 ", "max "), v]),
      ["min r_i", summary.min_r === null || summary.min_r === undefined ? "—" : fmt(summary.min_r, 3)],
      ["通视", fmtInt(summary.n_visible) + " / " + fmtInt(summary.n_pairs)],
      ["冗余", fmtInt(summary.redundancy)],
    ];
    node.innerHTML =
      '<div class="scenario-summary-title"><b>' + esc(summary.scenario_name || (scenario && scenario.name) || "—") +
      '</b><span>v' + esc(summary.scenario_version || (scenario && scenario.version) || 1) + '</span></div>' +
      '<dl class="scenario-measures">' + measures.map(([label, value]) =>
        '<div><dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd></div>'
      ).join('') + '</dl>' +
      '<div class="scenario-provenance"><span>父方案 <b>' + esc(parent) +
      '</b></span><span>快照 <b>' + esc(hash) + '</b></span></div>' +
      (summary.analysis_error ? '<p id="analysis-notice" class="analysis-notice">' + esc(summary.analysis_error) + '</p>' : '');

  }

  function styleContours(feature) {
    const major = feature.properties && feature.properties.index;
    return {
      pane: "contourPane",
      color: major ? "#8a5a22" : "#a97a42",
      weight: major ? 1.1 : 0.55,
      opacity: major ? 0.82 : 0.52,
      interactive: false,
    };
  }

  function styleObservations(feature) {
    const props = feature.properties || {};
    if (props.kind === "angle") {
      return {
        pane: "obsPane", color: "#2563eb", weight: 1.0,
        opacity: 0.42, dashArray: "2 4",
      };
    }
    if (props.kind === "leveling") {
      return { pane: "obsPane", color: "#f59e0b", weight: 2.0, opacity: 0.9, dashArray: "8 4" };
    }
    if (props.kind === "gnss3d") {
      return { pane: "obsPane", color: "#c084fc", weight: 2.0, opacity: 0.9, dashArray: null };
    }
    if (props.kind === "visibility") {
      return {
        pane: "obsPane",
        color: props.visible ? "#16a34a" : "#dc2626",
        weight: 1.6, opacity: 0.72,
        dashArray: props.visible ? null : "5 5",
      };
    }
    const visible = props.visible;
    return {
      pane: "obsPane",
      color: visible === true ? "#16a34a" : (visible === false ? "#dc2626" : "#0ea5e9"),
      weight: visible === true ? 2.2 : 2.0,
      opacity: 0.92,
      dashArray: visible === false ? "7 5" : null,
    };
  }

  function styleEllipses() {
    return {
      pane: "ellipsePane",
      color: "#8b5cf6",
      weight: 1.5,
      opacity: 0.94,
      fillColor: "#a78bfa",
      fillOpacity: 0.09,
      dashArray: "3 3",
    };
  }

  function confLabel(c) {  // design ellipse level of a feature (0.95 → "95%")
    return String(Math.round(Number(c || 0.95) * 10000) / 100) + "%";
  }
  // the dashboard's design layers follow the panel's confidence dropdown ("" = scenario default / 95 %)
  function designConf() {
    const el = document.getElementById("measured-confidence");
    return el && el.value !== "95" ? "&confidence=" + encodeURIComponent(el.value) : "";
  }

  function pointPopup(props) {
    const fixedTag = props.fixed
      ? '<span class="tag tag-fixed">固定</span>'
      : '<span class="tag tag-free">待定</span>';
    const lvl = confLabel(props.ellipse_confidence) + " 椭圆";
    const ellipse = props.ellipse_a_mm > 0
      ? "<span>" + lvl + "</span><span>" + fmt(props.ellipse_a_mm, 2) + " × " +
        fmt(props.ellipse_b_mm, 2) + " mm / " + fmt(props.ellipse_azimuth_deg, 1) + "°</span>"
      : "<span>" + lvl + "</span><span>固定点协方差为 0</span>";
    return '<h3>' + esc(props.name) + fixedTag + "</h3>" +
      '<div class="kv">' +
      "<span>E / N</span><span>" + fmt(props.E, 3) + " / " + fmt(props.N, 3) + " m</span>" +
      "<span>高程</span><span>" + fmt(props.elevation_m, 2) + " m</span>" +
      "<span>σE / σN</span><span>" + fmt(props.sigma_E_mm, 2) + " / " + fmt(props.sigma_N_mm, 2) + " mm</span>" +
      "<span>点位 mp</span><span>" + fmt(props.mp_mm, 2) + " mm</span>" +
      ellipse + spanPairs(pointNetworkPairs(props)) +
      "</div>";
  }

  function pointInspector(props) {
    const fixedTag = props.fixed
      ? '<span class="tag tag-fixed">固定</span>'
      : '<span class="tag tag-free">待定</span>';
    return "<h3>" + esc(props.name) + fixedTag + "</h3>" +
      '<dl class="kv">' +
      "<dt>E / N</dt><dd>" + fmt(props.E, 3) + " / " + fmt(props.N, 3) + " m</dd>" +
      "<dt>经纬度</dt><dd>" + fmt(props.lon, 6) + "°, " + fmt(props.lat, 6) + "°</dd>" +
      "<dt>DEM 高程</dt><dd>" + fmt(props.elevation_m, 2) + " m</dd>" +
      "<dt>σE / σN</dt><dd>" + fmt(props.sigma_E_mm, 2) + " / " + fmt(props.sigma_N_mm, 2) + " mm</dd>" +
      "<dt>点位 mp</dt><dd>" + fmt(props.mp_mm, 2) + " mm</dd>" +
      (props.ellipse_a_mm > 0
        ? "<dt>" + confLabel(props.ellipse_confidence) + " 椭圆</dt><dd>a=" + fmt(props.ellipse_a_mm, 2) + " mm, b=" +
          fmt(props.ellipse_b_mm, 2) + " mm, az=" + fmt(props.ellipse_azimuth_deg, 1) + "°</dd>"
        : "<dt>" + confLabel(props.ellipse_confidence) + " 椭圆</dt><dd>固定点，无误差椭圆</dd>") +
      dlPairs(pointNetworkPairs(props)) +
      "</dl>";
  }

  // [label, value] pairs for levelling dh / GNSS 3-D baselines and for height / 3-D datum points
  function networkObsPairs(props) {
    const value = props.kind === "leveling"
      ? ["高差 dh", fmt(props.value_m, 4) + " m"]
      : ["ΔX / ΔY / ΔZ", [props.dX, props.dY, props.dZ].map(v => fmt(v, 4)).join(" / ") + " m"];
    return [value, ["平面长度", fmt(props.distance_m / 1000, 3) + " km"],
      ["r_i / MDB", fmt(props.r_i, 4) + " / " + fmt(props.mdb, 2) + " " + (props.mdb_unit || "")]];
  }

  function pointNetworkPairs(props) {
    const out = [];
    if (props.fixed_h) out.push(["高程基准", "固定 H"]);
    if (props.sigma_H_mm !== undefined) out.push(["σH（设计）", fmt(props.sigma_H_mm, 2) + " mm"]);
    if (props.fixed_3d) out.push(["三维基准", "固定 XYZ"]);
    if (props.sigma_3d_mm !== undefined) out.push(["σ3D / σU（设计）", fmt(props.sigma_3d_mm, 2) + " / " + (props.sigma_ENU_mm ? fmt(props.sigma_ENU_mm[2], 2) : "—") + " mm"]);
    return out;
  }

  const spanPairs = pairs => pairs.map(([k, v]) => "<span>" + esc(k) + "</span><span>" + esc(v) + "</span>").join("");
  const dlPairs = pairs => pairs.map(([k, v]) => "<dt>" + esc(k) + "</dt><dd>" + esc(v) + "</dd>").join("");

  function precisionStats(summary) {
    const kind = String(summary.network_kind || "planar").split("+");
    const errors = summary.component_errors || {};
    const out = [];
    if (kind.includes("planar") && !errors.planar) out.push([fmt(summary.max_mp_mm, 2) + " mm", "最大 mp"]);
    if (summary.max_sigma_H_mm !== undefined && summary.max_sigma_H_mm !== null) out.push([fmt(summary.max_sigma_H_mm, 2) + " mm", "最大 σH"]);
    if (summary.max_sigma_3d_mm !== undefined && summary.max_sigma_3d_mm !== null) out.push([fmt(summary.max_sigma_3d_mm, 2) + " mm", "最大 σ3D"]);
    Object.keys(errors).forEach(k => out.push(["—", ({planar: "mp", leveling: "σH", gnss3d: "σ3D"}[k] || k) + " 无法计算"]));
    return out.length ? out : [[fmt(summary.max_mp_mm, 2) + " mm", "最大 mp"]];
  }

  function observationStatus(props) {
    if (props.kind === "angle") return { text: "设计角度", tag: "tag-angle" };
    if (props.kind === "leveling") return { text: "水准高差", tag: "tag-observed" };
    if (props.kind === "gnss3d") return { text: "GNSS 三维基线", tag: "tag-observed" };
    if (props.kind === "visibility") {
      return props.visible
        ? { text: "通视（未作为设计观测）", tag: "tag-ok" }
        : { text: props.status === "marginal" ? "临界" : "遮挡", tag: "tag-bad" };
    }
    if (props.visible === true) return { text: "通视", tag: "tag-ok" };
    if (props.visible === false) return { text: "遮挡", tag: "tag-bad" };
    return { text: "设计观测", tag: "tag-observed" };
  }

  function observationPopup(props) {
    const status = observationStatus(props);
    const title = props.kind === "angle"
      ? "∠" + esc(props.backsight) + "-" + esc(props.station) + "-" + esc(props.foresight)
      : esc(props.from) + " – " + esc(props.to);
    let kv = "";
    if (props.kind === "leveling" || props.kind === "gnss3d") {
      kv = spanPairs(networkObsPairs(props));
    } else if (props.kind === "angle") {
      kv = "<span>观测值</span><span>" + fmt(props.value_deg, 5) + "°</span>" +
        "<span>r_i</span><span>" + fmt(props.r_i, 4) + "</span>" +
        "<span>MDB</span><span>" + fmt(props.mdb, 3) + " " + esc(props.mdb_unit || "") + "</span>";
    } else {
      kv = "<span>平距</span><span>" + fmt(props.distance_m / 1000, 3) + " km</span>" +
        "<span>最小净空</span><span>" + fmt(props.min_clearance_m, 2) + " m</span>" +
        "<span>位置</span><span>" + fmt(props.min_distance_m, 1) + " m 处</span>" +
        (props.obstruction
          ? "<span>遮挡点</span><span>E " + fmt(props.obstruction.E, 1) + ", N " +
            fmt(props.obstruction.N, 1) + ", H " + fmt(props.obstruction.elevation_m, 2) + " m</span>"
          : "<span>剖面</span><span>" + fmtInt(props.samples) + " 个采样点</span>") +
        "<span>r_i / MDB</span><span>" + fmt(props.r_i, 4) + " / " +
        fmt(props.mdb, 3) + " " + esc(props.mdb_unit || "") + "</span>";
    }
    return "<h3>" + title + '<span class="tag ' + status.tag + '">' + status.text + "</span></h3>" +
      '<div class="kv">' + kv + "</div>";
  }

  function observationInspector(props) {
    const status = observationStatus(props);
    const title = props.kind === "angle"
      ? "∠" + esc(props.backsight) + "-" + esc(props.station) + "-" + esc(props.foresight)
      : esc(props.from) + " – " + esc(props.to);
    let body = "";
    if (props.kind === "leveling" || props.kind === "gnss3d") {
      body = dlPairs(networkObsPairs(props));
    } else if (props.kind === "angle") {
      body = "<dt>观测值</dt><dd>" + fmt(props.value_deg, 5) + "°</dd>" +
        "<dt>测站</dt><dd>" + esc(props.station) + "</dd>" +
        "<dt>r_i</dt><dd>" + fmt(props.r_i, 4) + "</dd>" +
        "<dt>MDB</dt><dd>" + fmt(props.mdb, 3) + " " + esc(props.mdb_unit || "") + "</dd>";
    } else {
      body = "<dt>平距</dt><dd>" + fmt(props.distance_m / 1000, 3) + " km</dd>" +
        "<dt>最小净空</dt><dd>" + fmt(props.min_clearance_m, 2) + " m</dd>" +
        "<dt>最小位置</dt><dd>距起点 " + fmt(props.min_distance_m, 1) + " m</dd>" +
        "<dt>采样 / 无效</dt><dd>" + fmtInt(props.samples) + " / " + fmtInt(props.nodata_count) + "</dd>" +
        "<dt>r_i / MDB</dt><dd>" + fmt(props.r_i, 4) + " / " + fmt(props.mdb, 3) +
        " " + esc(props.mdb_unit || "") + "</dd>" +
        (props.obstruction
          ? "<dt>遮挡点</dt><dd>E " + fmt(props.obstruction.E, 1) + ", N " +
            fmt(props.obstruction.N, 1) + ", H " + fmt(props.obstruction.elevation_m, 2) + " m</dd>"
          : "");
    }
    return "<h3>" + title + '<span class="tag ' + status.tag + '">' + status.text + "</span></h3>" +
      '<dl class="kv">' + body + "</dl>" +
      "<p class=\"muted\">点击剖面按钮或在剖面模式下点击地图两点，查看详细曲线。</p>";
  }

  function makePointLayer(geojson) {
    return L.geoJSON(geojson, {
      pane: "pointPane",
      pointToLayer: function (feature, latlng) {
        const fixed = feature.properties.fixed;
        const icon = L.divIcon({
          className: "point-icon",
          html: '<div class="point-marker ' + (fixed ? "fixed" : "unknown") + '"></div>',
          iconSize: [17, 17],
          iconAnchor: [8.5, 8.5],
        });
        const marker = L.marker(latlng, { icon: icon, pane: "pointPane" });
        marker.bindTooltip(feature.properties.name, {
          permanent: true,
          direction: "right",
          offset: [9, 0],
          className: "point-tooltip",
        });
        marker.bindPopup(pointPopup(feature.properties), { maxWidth: 330 });
        marker.on("click", function () {
          setInspector(pointInspector(feature.properties));
        });
        return marker;
      },
    });
  }

  function makeEllipseLayer(geojson) {
    return L.geoJSON(geojson, {
      pane: "ellipsePane", style: styleEllipses,
      onEachFeature: function (feature, layer) {
        const props = feature.properties;
        layer.bindPopup("<h3>" + esc(props.name) + " · " + confLabel(props.confidence) + " 误差椭圆</h3>" +
          '<div class="kv"><span>半长轴 a</span><span>' + fmt(props.a_mm, 2) + " mm</span>" +
          "<span>半短轴 b</span><span>" + fmt(props.b_mm, 2) + " mm</span>" +
          "<span>方位角</span><span>" + fmt(props.azimuth_deg, 1) + "°</span>" +
          "<span>显示放大</span><span>" + fmtInt(props.scale) + " ×</span></div>");
        layer.on("click", function () {
          setInspector("<h3>" + esc(props.name) + " · " + confLabel(props.confidence) + ' 椭圆</h3><dl class="kv">' +
            "<dt>半长轴 a</dt><dd>" + fmt(props.a_mm, 2) + " mm</dd>" +
            "<dt>半短轴 b</dt><dd>" + fmt(props.b_mm, 2) + " mm</dd>" +
            "<dt>方位角</dt><dd>" + fmt(props.azimuth_deg, 1) + "°</dd>" +
            "<dt>置信度</dt><dd>" + fmt(props.confidence * 100, 1) + "%</dd>" +
            "<dt>图上放大</dt><dd>" + fmtInt(props.scale) + " ×</dd></dl>");
        });
      },
    });
  }

  function makeObservationLayer(geojson) {
    return L.geoJSON(geojson, {
      pane: "obsPane", style: styleObservations,
      onEachFeature: function (feature, layer) {
        const props = feature.properties;
        layer.bindPopup(observationPopup(props), { maxWidth: 360 });
        layer.on("click", function () { setInspector(observationInspector(props)); });
      },
    });
  }

  function removeGroup(name) {
    const group = state.groups[name];
    if (group && map.hasLayer(group)) map.removeLayer(group);
  }

  function setEllipseLabels(layersPayload) {
    const level = confLabel((layersPayload.analysis || {}).confidence);
    ["lyr-ellipses-label", "legend-ellipse-label"].forEach((id, i) => {
      const el = document.getElementById(id);
      if (el) el.textContent = level + (i ? " 椭圆" : " 误差椭圆（放大）");
    });
  }
  function applyScenarioLayers(layersPayload) {
    setEllipseLabels(layersPayload);
    const byId = {};
    layersPayload.layers.forEach(function (layer) { byId[layer.id] = layer; });
    removeGroup("observations");
    removeGroup("ellipses");
    removeGroup("points");
    if (window.ctrlnetClearEllipses) window.ctrlnetClearEllipses();  // measured ellipses belong to the previous scenario
    if (byId.observations) {
      state.groups.observations = makeObservationLayer(byId.observations.geojson);
    }
    if (byId.ellipses) {
      state.groups.ellipses = makeEllipseLayer(byId.ellipses.geojson);
      window.ctrlnetDesignEllipses = state.groups.ellipses;  // e2e: the drawn dashboard design overlay
    }
    if (byId.points) {
      state.groups.points = makePointLayer(byId.points.geojson);
    }
    const checks = {
      observations: document.getElementById("lyr-observations"),
      ellipses: document.getElementById("lyr-ellipses"),
      points: document.getElementById("lyr-points"),
    };
    Object.keys(checks).forEach(function (key) {
      const input = checks[key];
      if (input && input.checked && state.groups[key]) state.groups[key].addTo(map);
    });
  }

  function addLayerGroups(layersPayload) {
    const byId = {};
    layersPayload.layers.forEach(function (layer) { byId[layer.id] = layer; });

    state.groups.hillshade = L.layerGroup();
    const hs = byId.hillshade;


    state.hasDem = layersPayload.dem !== false;
    ["lyr-hillshade", "lyr-contours"].forEach(function (id) {
      const input = document.getElementById(id);
      if (input && !state.hasDem) { input.checked = false; input.disabled = true; input.title = "该工程未配置 DEM"; }
    });
    state.groups.contours = L.geoJSON(byId.contours ? byId.contours.geojson : {type: "FeatureCollection", features: []}, {
      pane: "contourPane", style: styleContours, interactive: false,
    });

    state.groups.scan = L.layerGroup();
    state.groups.gcp = L.layerGroup();

    [state.groups.hillshade, state.groups.contours, state.groups.scan, state.groups.gcp]
      .forEach(function (group) { group.addTo(map); });

    state.tempLayer = L.layerGroup().addTo(map);
    state.profileLayer = L.layerGroup().addTo(map);
    applyScenarioLayers(layersPayload);
    bindLayerToggles();
    getJSON("/api/tiles").then(function (data) {
      const select = document.getElementById("offline-tiles");
      data.resources.forEach(function (resource) {
        const option = document.createElement("option");
        option.value = resource.name; option.textContent = resource.name;
        select.appendChild(option);
      });
      let overlay = null;
      select.addEventListener("change", function () {
        if (overlay) map.removeLayer(overlay);
        if (select.value) {
          overlay = L.imageOverlay("/api/tiles/" + encodeURIComponent(select.value) + "/overlay.png",
            data.bounds, {pane: "hillshadePane", opacity: 0.8}).addTo(map);
        }
      });
    }).catch(function (error) { console.warn("离线瓦片资源读取失败", error); });
  }

  function bindLayerToggles() {
    if (state.togglesBound) return;
    state.togglesBound = true;
    const mapping = {
      "lyr-hillshade": "hillshade",
      "lyr-contours": "contours",
      "lyr-observations": "observations",
      "lyr-ellipses": "ellipses",
      "lyr-points": "points",
      "lyr-scan": "scan",
      "lyr-gcp": "gcp",
    };
    Object.keys(mapping).forEach(function (id) {
      const input = document.getElementById(id);
      input.addEventListener("change", function () {
        const group = state.groups[mapping[id]];
        if (!group) return;
        if (input.checked) group.addTo(map); else map.removeLayer(group);
      });
    });
  }

  function fitScenarioView(points, maxZoom) {
    if (points && points.length) {
      const lats = points.map(function (p) { return p.N; });
      const lngs = points.map(function (p) { return p.E; });
      map.fitBounds([[Math.min.apply(null, lats), Math.min.apply(null, lngs)],
        [Math.max.apply(null, lats), Math.max.apply(null, lngs)]], {
        paddingTopLeft: [24, 64],
        paddingBottomRight: [24, 24],
        maxZoom: maxZoom === undefined ? 6 : maxZoom,
      });
    }
  }

  function fitInitialView(project) {
    const summary = project.summary || {};
    const dem = (summary.dem && summary.dem.bounds_native) || null;
    if (dem) {
      const bounds = [[dem[1], dem[0]], [dem[3], dem[2]]];
      map.setMaxBounds(L.latLngBounds(bounds).pad(0.6));
    }
    fitScenarioView(project.points || [], 6);
    window.setTimeout(function () { map.invalidateSize(); }, 80);
  }

  function bindMapEvents() {
    if (state.controlsBound) return;
    state.controlsBound = true;

    map.on("mousemove", function (event) {
      const E = event.latlng.lng;
      const N = event.latlng.lat;
      document.getElementById("status-coord").textContent =
        "E " + fmt(E, 1) + " / N " + fmt(N, 1) + " m · zoom " + map.getZoom();
    });

    map.on("click", function (event) {
      const E = Number(event.latlng.lng);
      const N = Number(event.latlng.lat);
      state.profilePoints.push([E, N]);
      L.circleMarker([N, E], {
        pane: "profilePane", radius: 5, color: "#fbbf24", weight: 2,
        fillColor: "#f59e0b", fillOpacity: 0.65,
      }).addTo(state.tempLayer);
      if (state.tempLayer.getLayers().length > 1) {
        const pts = state.tempLayer.getLayers().map(function (layer) { return layer.getLatLng(); });
        L.polyline(pts, { pane: "profilePane", color: "#fbbf24", weight: 1.5, dashArray: "4 4" })
          .addTo(state.tempLayer);
      }
      if (state.profilePoints.length === 2) {
        const from = state.profilePoints[0];
        const to = state.profilePoints[1];
        state.tempLayer.clearLayers();
        state.profilePoints = [];
        showProfile(from[0].toFixed(3) + "," + from[1].toFixed(3),
          to[0].toFixed(3) + "," + to[1].toFixed(3));
      }
    });
  }

  function noRegistration() {
    // Imported projects have no scan-registration demo: hide its controls instead of failing boot.
    state.registration = null;
    ["lyr-scan", "lyr-gcp", "reload-registration"].forEach(function (id) {
      const node = document.getElementById(id);
      if (node) { if ("checked" in node) node.checked = false; node.disabled = true; node.title = "该工程没有扫描图配准示例"; }
    });
    const status = document.getElementById("registration-status");
    if (status) status.textContent = "该工程没有扫描图配准示例。";
    window.ctrlnetReady = true;
    return null;
  }

  function loadRegistration() {
    return getJSON("/api/registration/demo").catch(function (error) {
      if (/ → 404 /.test(error.message)) return null;
      throw error;
    }).then(function (data) {
      if (data === null) return noRegistration();
      state.registration = data;
      const status = document.getElementById("registration-status");
      if (state.groups.scan) state.groups.scan.clearLayers();
      if (state.groups.gcp) state.groups.gcp.clearLayers();

      const overlay = L.imageOverlay(data.overlay_url, data.overlay_bounds, {
        pane: "scanPane", opacity: data.opacity || 0.48, interactive: false,
        className: "scan-overlay",
      });
      overlay.on("load", function () { window.ctrlnetReady = true; });
      overlay.on("error", function () {
        window.ctrlnetReady = true;
        status.textContent = "配准叠加影像加载失败，请检查后端日志。";
      });
      state.groups.scan.addLayer(overlay);

      const controls = data.control_points || [];
      controls.forEach(function (point) {
        const icon = L.divIcon({
          className: "gcp-icon",
          html: '<div class="gcp-marker"></div>',
          iconSize: [18, 18], iconAnchor: [9, 9],
        });
        const marker = L.marker([point.N, point.E], {
          icon: icon, pane: "gcpPane",
          title: point.label + " · Δ " + fmt(point.residual_m, 2) + " m",
        });
        marker.bindTooltip(esc(point.label) + '<span class="gcp-residual">Δ ' + fmt(point.residual_m, 2) + " m</span>", {
          permanent: true, direction: "top", offset: [0, -10], className: "gcp-tooltip",
        });
        marker.bindPopup("<h3>" + esc(point.label) + " · 配准控制点</h3>" +
          '<div class="kv"><span>像素 col,row</span><span>' + fmt(point.col, 2) + ", " + fmt(point.row, 2) + "</span>" +
          "<span>E / N</span><span>" + fmt(point.E, 3) + " / " + fmt(point.N, 3) + " m</span>" +
          "<span>ΔE / ΔN</span><span>" + fmt(point.residual_E_m, 2) + " / " + fmt(point.residual_N_m, 2) + " m</span>" +
          "<span>残差</span><span>" + fmt(point.residual_m, 2) + " m</span></div>");
        marker.on("click", function () {
          setInspector("<h3>" + esc(point.label) + ' · 配准控制点</h3><dl class="kv">' +
            "<dt>像素坐标</dt><dd>col=" + fmt(point.col, 3) + ", row=" + fmt(point.row, 3) + "</dd>" +
            "<dt>目标 E / N</dt><dd>" + fmt(point.E, 3) + " / " + fmt(point.N, 3) + " m</dd>" +
            "<dt>ΔE / ΔN</dt><dd>" + fmt(point.residual_E_m, 2) + " / " + fmt(point.residual_N_m, 2) + " m</dd>" +
            "<dt>平面残差</dt><dd>" + fmt(point.residual_m, 2) + " m</dd></dl>");
        });
        state.groups.gcp.addLayer(marker);
      });

      (data.check_points || []).forEach(function (point) {
        const marker = L.circleMarker([point.N, point.E], {
          pane: "gcpPane", radius: 6, color: "#f9a8d4", weight: 2,
          dashArray: "3 2", fillColor: "#fce7f3", fillOpacity: 0.4,
        });
        marker.bindTooltip(point.label + " · 检查 " + fmt(point.residual_m, 2) + " m", {
          direction: "bottom", offset: [0, 8], className: "gcp-tooltip",
        });
        state.groups.gcp.addLayer(marker);
      });

      document.getElementById("reg-n").textContent = fmtInt(data.n_control_points) + " 对";
      document.getElementById("reg-rms").textContent = fmt(data.rms_m, 3) + " m";
      document.getElementById("reg-check-n").textContent =
        data.check_points ? fmtInt(data.check_points.length) + " 个" : "—";
      document.getElementById("reg-check-rms").textContent =
        data.check_rms_m === undefined ? "—" : fmt(data.check_rms_m, 3) + " m";
      status.textContent = "已用 4 个控制点求解六参数仿射；RMS " +
        fmt(data.rms_m, 3) + " m，检查点 RMS " + fmt(data.check_rms_m, 3) +
        " m。半透明叠加已启用。";

      const p = data.parameters;
      document.getElementById("registration-detail").classList.remove("muted");
      document.getElementById("registration-detail").innerHTML =
        "<dl><dt>模型</dt><dd>E=a0+a1·col+a2·row<br>N=b0+b1·col+b2·row</dd>" +
        '<dt>仿射参数</dt><dd class="param">' + ["a0", "a1", "a2", "b0", "b1", "b2"].map(function (key) {
          return "<span>" + key + "=" + fmt(p[key], key.endsWith("0") ? 3 : 5) + "</span>";
        }).join("") + "</dd>" +
        "<dt>控制点残差</dt><dd>" + (data.control_points || []).map(function (pt) {
          return esc(pt.label) + " " + fmt(pt.residual_m, 2) + " m";
        }).join("，") + "</dd>" +
        "<dt>检查点</dt><dd>" + (data.check_points || []).map(function (pt) {
          return esc(pt.label) + " " + fmt(pt.residual_m, 2) + " m";
        }).join("，") + "</dd>" +
        "<dt>影像</dt><dd>" + esc(data.image_name) + " · " + data.overlay_size[0] + "×" + data.overlay_size[1] + " px</dd></dl>";

      window.ctrlnetRegistration = data;
      return data;
    }).catch(function (error) {
      document.getElementById("registration-status").textContent = "配准演示载入失败：" + error.message;
      window.ctrlnetReady = true;
      throw error;
    });
  }

  function chartSVG(data) {
    const W = 340, H = 188;
    const pad = { left: 54, right: 9, top: 14, bottom: 29 };
    const profile = data.profile;
    const xs = profile.distance_m;
    const zs = profile.elevation_m;
    const los = profile.los_m;
    const validZ = zs.filter(function (v) { return v !== null && v !== undefined; });
    const validL = los.filter(function (v) { return v !== null && v !== undefined; });
    if (!validZ.length) return '<div class="chart-placeholder">剖面全部落在 DEM 有效范围之外</div>';
    let yMin = Math.min.apply(null, validZ.concat(validL));
    let yMax = Math.max.apply(null, validZ.concat(validL));
    if (!isFinite(yMin) || !isFinite(yMax)) return '<div class="chart-placeholder">剖面无效</div>';
    const span = Math.max(yMax - yMin, 8);
    yMin -= span * 0.12;
    yMax += span * 0.12;
    const xMax = Math.max(xs[xs.length - 1], 1);
    const sx = function (x) { return pad.left + (x / xMax) * (W - pad.left - pad.right); };
    const sy = function (y) { return pad.top + (1 - (y - yMin) / (yMax - yMin)) * (H - pad.top - pad.bottom); };

    function pathFor(values, closeToBottom) {
      let path = "";
      values.forEach(function (value, index) {
        if (value === null || value === undefined) return;
        path += (path === "" ? "M" : "L") + sx(xs[index]).toFixed(2) + " " + sy(value).toFixed(2) + " ";
      });
      if (closeToBottom && path !== "") {
        path += "L" + sx(xMax).toFixed(2) + " " + sy(yMin).toFixed(2) + " " +
          "L" + sx(0).toFixed(2) + " " + sy(yMin).toFixed(2) + " Z";
      }
      return path;
    }

    const terrainPath = pathFor(zs, true);
    const losPath = pathFor(los, false);
    let grid = "";
    for (let i = 0; i <= 4; i += 1) {
      const y = yMin + ((yMax - yMin) * i) / 4;
      const py = sy(y);
      grid += '<line x1="' + pad.left + '" y1="' + py.toFixed(1) + '" x2="' + (W - pad.right) +
        '" y2="' + py.toFixed(1) + '" stroke="#334155" stroke-width="0.6" opacity="0.75"/>';
      grid += '<text class="profile-axis-label" x="' + (pad.left - 6) + '" y="' + py.toFixed(1) +
        '" dy=".35em" text-anchor="end">' + Math.round(y) + "</text>";
    }
    const xTicks = [0, 0.5, 1];
    let xLabels = "";
    xTicks.forEach(function (fraction) {
      const x = xMax * fraction;
      const px = sx(x);
      const anchor = fraction === 0 ? "start" : (fraction === 1 ? "end" : "middle");
      xLabels += '<text class="profile-axis-label" x="' + px.toFixed(1) + '" y="' + (H - 8) +
        '" text-anchor="' + anchor + '">' +
        (x / 1000).toFixed(1) + " km</text>";
      xLabels += '<line x1="' + px.toFixed(1) + '" y1="' + pad.top + '" x2="' + px.toFixed(1) +
        '" y2="' + (H - pad.bottom) + '" stroke="#334155" stroke-width="0.6" opacity="0.55"/>';
    });

    let obstruction = "";
    if (data.obstruction) {
      const ox = sx(data.obstruction.distance_m);
      const oy = sy(data.obstruction.elevation_m);
      obstruction = '<line x1="' + ox.toFixed(1) + '" y1="' + pad.top + '" x2="' + ox.toFixed(1) +
        '" y2="' + (H - pad.bottom) + '" stroke="#ef4444" stroke-width="0.9" stroke-dasharray="3 3"/>' +
        '<circle cx="' + ox.toFixed(1) + '" cy="' + oy.toFixed(1) + '" r="4.2" fill="#ef4444" stroke="#fff" stroke-width="1"/>';
    }
    const color = data.visible ? "#22c55e" : "#ef4444";
    const terrainColor = "#d6b47a";
    return '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="DEM 剖面图">' +
      '<rect x="0" y="0" width="' + W + '" height="' + H + '" rx="9" fill="#07111f" stroke="#273449"/>' +
      grid + xLabels +
      '<path d="' + terrainPath + '" fill="#8a6a3c" fill-opacity="0.32" stroke="' + terrainColor + '" stroke-width="1.15"/>' +
      '<path d="' + losPath + '" fill="none" stroke="' + color + '" stroke-width="1.8" stroke-dasharray="5 3"/>' +
      obstruction +
      '</svg><ul class="profile-chart-legend">' +
      '<li><span aria-hidden="true" style="border-color:' + terrainColor + '"></span>地形高程（m）</li>' +
      '<li><span aria-hidden="true" class="profile-los-key" style="border-color:' + color + '"></span>曲率折光视线</li>' +
      '</ul>';
  }

  function renderProfileSummary(data) {
    const statusMap = { visible: "通视", blocked: "遮挡", marginal: "临界", unknown: "不确定" };
    const status = data.status;
    const klass = data.visible ? "ok" : "bad";
    const from = data.from.label || "起点";
    const to = data.to.label || "终点";
    let html = '<div class="profile-route"><strong>' + esc(from) + " → " + esc(to) +
      '</strong><span class="profile-result ' + klass + '">' + esc(statusMap[status] || status) + '</span></div>' +
      '<dl class="profile-metrics"><div><dt>距离</dt><dd>' + fmt(data.distance_m / 1000, 3) +
      ' <span>km</span></dd></div><div><dt>最小净空</dt><dd>' + fmt(data.min_clearance_m, 2) +
      ' <span>m</span></dd></div>';
    if (data.obstruction) {
      html += '<div class="profile-obstruction"><dt>遮挡点距起点</dt><dd>' + fmt(data.obstruction.distance_m, 1) + ' <span>m</span></dd></div>';
    }
    html += '</dl><dl class="profile-parameters" aria-label="通视计算参数">' +
      '<div><dt>折光系数 k</dt><dd>' + fmt(data.analysis.k, 2) + '</dd></div>' +
      '<div><dt>地球半径 R</dt><dd>' + fmtInt(data.analysis.R_m) + ' m</dd></div>' +
      '<div><dt>仪器高 / 目标高</dt><dd>' + fmt(data.analysis.instrument_height_m, 1) +
      ' / ' + fmt(data.analysis.target_height_m, 1) + ' m</dd></div>' +
      '<div><dt>采样点数</dt><dd>' + fmtInt(data.samples) + '</dd></div></dl>';
    document.getElementById("profile-summary").innerHTML = html;
  }

  function showProfile(from, to) {
    const mode = document.getElementById("profile-mode");
    if (state.hasDem === false) {
      mode.textContent = "该工程未配置 DEM，剖面/通视不可用";
      return Promise.resolve(null);
    }
    mode.textContent = "计算中…";
    return getJSON("/api/profile?from=" + encodeURIComponent(from) + "&to=" + encodeURIComponent(to))
      .then(function (data) {
        state.lastProfile = data;
        if (state.profileLayer) state.profileLayer.clearLayers();
        const lineColor = data.visible ? "#22c55e" : "#ef4444";
        L.polyline([[data.from.N, data.from.E], [data.to.N, data.to.E]], {
          pane: "profilePane", color: lineColor, weight: 3.2, opacity: 0.95, dashArray: "8 5",
        }).addTo(state.profileLayer);
        [[data.from, "起点"], [data.to, "终点"]].forEach(function (item) {
          L.circleMarker([item[0].N, item[0].E], {
            pane: "profilePane", radius: 6, color: "#fbbf24", weight: 2,
            fillColor: "#fef3c7", fillOpacity: 0.85,
          }).bindTooltip(item[1] + " " + item[0].label, { className: "gcp-tooltip" })
            .addTo(state.profileLayer);
        });
        document.getElementById("profile-chart").innerHTML = chartSVG(data);
        renderProfileSummary(data);
        mode.textContent = "已绘制";
        document.getElementById("status-mode").textContent =
          "剖面 " + (data.from.label || "起点") + " → " + (data.to.label || "终点") +
          " · " + (data.visible ? "通视" : "遮挡");
        window.lastProfile = data;
        return data;
      })
      .catch(function (error) {
        mode.textContent = "失败";
        document.getElementById("profile-summary").textContent = "剖面请求失败：" + error.message;
        showError("剖面请求失败：" + error.message);
        throw error;
      });
  }

  let terrainSequence = 0;
  let terrainTimer;
  async function refreshTerrain() {
    if (!state.groups.contours) return;
    if (state.hasDem === false) {
      const note = document.getElementById("terrain-status");
      if (note) note.textContent = "该工程未配置 DEM：仅显示控制网（剖面/通视/等高线不可用）";
      return;
    }
    const sequence = ++terrainSequence;
    const b = map.getBounds();
    const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
    const query = "?bbox=" + bbox.join(",") + "&zoom=" + map.getZoom();
    const status = document.getElementById("terrain-status");
    status.textContent = "地形加载中…";
    status.setAttribute("aria-busy", "true");
    try {
      const data = await getJSON("/api/terrain/contours" + query);
      if (sequence !== terrainSequence) return;
      state.groups.contours.clearLayers();
      state.groups.contours.addData(data);
      const image = L.imageOverlay("/api/terrain/hillshade" + query,
        [[bbox[1], bbox[0]], [bbox[3], bbox[2]]],
        {pane: "hillshadePane", opacity: 0.92, interactive: false});
      // The raster is rendered over the DEM intersection, not the full viewport.
      const d = state.project.summary.dem.bounds_native;
      if (bbox[2] <= d[0] || bbox[0] >= d[2] || bbox[3] <= d[1] || bbox[1] >= d[3]) {
        state.groups.hillshade.clearLayers();
        status.textContent = "视窗在 DEM 范围之外";
        return;
      }
      image.setBounds([[Math.max(bbox[1], d[1]), Math.max(bbox[0], d[0])],
        [Math.min(bbox[3], d[3]), Math.min(bbox[2], d[2])]]);
      image.on("load", function () {
        if (sequence !== terrainSequence) { state.groups.hillshade.removeLayer(image); return; }
        state.groups.hillshade.clearLayers();
        state.groups.hillshade.addLayer(image);
      });
      image.on("error", function () { if (sequence === terrainSequence) status.textContent = "地形影像加载失败；移动地图重试"; });
      // Start loading without discarding the previous image.
      image.addTo(state.groups.hillshade);
      status.textContent = "视窗 E/N " + bbox.map(function(v) { return v.toFixed(0); }).join(", ") +
        " · zoom " + data.view.zoom + " · " + data.view.feature_count + " 条 / " +
        data.view.vertex_count + " 顶点 · 采样 " + fmt(data.view.sample_spacing_m, 1) +
        " m · 等高距 " + data.view.interval_m + " m";
      window.ctrlnetTerrainView = data.view;
    } catch (error) {
      if (sequence === terrainSequence) status.textContent = "地形加载失败；移动地图重试：" + error.message;
    } finally {
      if (sequence === terrainSequence) status.setAttribute("aria-busy", "false");
    }
  }
  map.on("moveend", function () {
    ++terrainSequence;
    window.clearTimeout(terrainTimer);
    terrainTimer = window.setTimeout(refreshTerrain, 180);
  });

  function currentScenario() {
    return (state.scenarios || []).filter(function (scenario) {
      return scenario.id === state.selectedScenario;
    })[0] || null;
  }

  function buildScenarioOptions() {
    const select = document.getElementById("scenario-select");
    select.innerHTML = (state.scenarios || []).map(function (scenario) {
      return '<option value="' + esc(scenario.id) + '">' + esc(scenario.name) +
        " · v" + esc(scenario.version) + " · " + esc(scenario.n_observations) + " obs</option>";
    }).join("");
    if (state.selectedScenario) select.value = state.selectedScenario;
  }

  // 往返 / 对向 / 重复观测: the dashboard's repeats panel as the API's `repeats` JSON ("" when off); mode "identify" = statistics only
  function repeatsSettings(mode) {
    const el = id => document.getElementById(id);
    const sel = el("measured-repeats");
    const m = mode || (sel ? sel.value : "");
    if (!m) return "";
    const cfg = {mode: m === "identify" ? "individual" : m, families: ["distance", "leveling"], tolerance: {}};
    const rho = el("measured-repeats-rho") ? el("measured-repeats-rho").value.trim() : "";
    if (rho) cfg.correlation = rho.toLowerCase() === "scale" ? "scale" : Number(rho);
    if (el("measured-repeats-lev") && el("measured-repeats-lev").value) cfg.tolerance.leveling = {grade: el("measured-repeats-lev").value};
    if (el("measured-repeats-dist") && el("measured-repeats-dist").value)
      cfg.tolerance.distance = {grade: el("measured-repeats-dist").value, instrument_mm: Number(el("measured-repeats-instr").value)};
    if (el("measured-repeats-trig") && el("measured-repeats-trig").checked) {
      cfg.families.push("trig");
      cfg.trig = {};
      const z = el("measured-repeats-zen").value.trim();
      if (z !== "") cfg.trig.sigma_zenith_arcsec = Number(z);
      if (el("measured-repeats-trig-grade").value) cfg.tolerance.trig = {grade: el("measured-repeats-trig-grade").value};
    }
    return JSON.stringify(cfg);
  }

  function updateReportLinks() {
    const sid = state.selectedScenario || "";
    let query = "?scenario=" + encodeURIComponent(sid);
    // the report's measured section follows the measured panel's model choice
    const model = document.getElementById("measured-model");
    if (model && model.value === "hybrid") {
      const zeta = document.getElementById("measured-zeta");
      query += "&measured_model=hybrid&measured_zeta=" + encodeURIComponent(zeta ? zeta.value : "none");
    }
    const globalAlpha = document.getElementById("measured-global-alpha");
    if (globalAlpha) query += "&global_alpha=" + encodeURIComponent(globalAlpha.value);
    const cap = document.getElementById("measured-max-remove");
    if (cap && cap.value.trim() !== "") query += "&max_remove=" + encodeURIComponent(cap.value.trim());
    const ldat = document.getElementById("measured-leveling-datum");
    if (ldat && ldat.value && ldat.value !== "auto") query += "&leveling_datum=" + encodeURIComponent(ldat.value);
    const qst = document.getElementById("measured-quasi-stable");
    if (qst && qst.value.trim()) query += "&quasi_stable=" + encodeURIComponent(qst.value.trim());
    const vq = document.getElementById("measured-vce");  // variance components of the report's hybrid section
    if (vq && model && model.value === "hybrid" && vq.value !== "none") {
      query += "&vce=" + encodeURIComponent(vq.value);
      const vr = document.getElementById("measured-vce-reference"), vm = document.getElementById("measured-vce-minred");
      if (vr && vr.value) query += "&vce_reference=" + encodeURIComponent(vr.value);
      if (vm && String(vm.value).trim() !== "") query += "&vce_min_redundancy=" + encodeURIComponent(String(vm.value).trim());
    }
    const tol = document.getElementById("measured-tolerance");  // the report's ellipse section checks the same tolerance
    if (tol && tol.value.trim()) query += "&tolerance=" + encodeURIComponent(tol.value.trim());
    const ra = document.getElementById("measured-reliab-alpha"), rp = document.getElementById("measured-reliab-power");
    if (ra && String(ra.value).trim() !== "") query += "&reliability_alpha=" + encodeURIComponent(String(ra.value).trim());
    if (rp && String(rp.value).trim() !== "") query += "&reliability_power=" + encodeURIComponent(String(rp.value).trim());
    const js = document.getElementById("measured-joint-snooping");  // report's measured section: same snooping mode
    if (js && js.value && model && model.value !== "hybrid") query += "&joint_snooping=" + encodeURIComponent(js.value);
    const rpt = repeatsSettings();  // report's measured section: same repeats handling
    if (rpt) query += "&repeats=" + encodeURIComponent(rpt);
    const conf = document.getElementById("measured-confidence");  // …at the same ellipse confidence level
    if (conf && conf.value !== "95") query += "&confidence=" + encodeURIComponent(conf.value);
    const grade = document.getElementById("closure-grade");  // the report's closure section uses the closure panel's grade / a / b
    if (grade && grade.value !== "3") query += "&closure_grade=" + encodeURIComponent(grade.value);
    const terrain = document.getElementById("closure-terrain"), rule = document.getElementById("closure-gnss-rule");
    const levStd = document.getElementById("closure-leveling-standard");
    if (terrain && terrain.value !== "plain") query += "&terrain=" + encodeURIComponent(terrain.value);
    if (levStd && levStd.value && levStd.value !== "gb12898") query += "&leveling_standard=" + encodeURIComponent(levStd.value);
    if (rule && rule.value !== "gb18314") query += "&gnss_rule=" + encodeURIComponent(rule.value);
    const ring = document.getElementById("closure-ring-sides"), trv = document.getElementById("closure-traverse");
    if (ring && ring.value && ring.value !== "off") query += "&ring_sides=" + encodeURIComponent(ring.value);
    if (trv && trv.checked) query += "&traverse_check=true";
    const edmEl0 = document.getElementById("closure-edm");
    if (edmEl0 && edmEl0.checked) query += "&edm_check=true";
    const apEl0 = document.getElementById("closure-auto-pair");
    if (apEl0 && apEl0.checked) query += "&auto_pair=true";
    const ga = document.getElementById("closure-gnss-a"), gb = document.getElementById("closure-gnss-b");
    if (ga && gb && (Number(ga.value) !== 10 || Number(gb.value) !== 5) && ga.value !== "" && gb.value !== "")
      query += "&gnss_a=" + encodeURIComponent(ga.value) + "&gnss_b=" + encodeURIComponent(gb.value);
    const ggrade = document.getElementById("closure-gnss-grade"), edition = document.getElementById("closure-edition");
    if (ggrade && ggrade.value) query += "&gnss_grade=" + encodeURIComponent(ggrade.value);
    if (edition && edition.value && edition.value !== "2024") query += "&edition=" + encodeURIComponent(edition.value);
    const maxn = document.getElementById("closure-max-n");
    if (maxn && maxn.value.trim()) query += "&max_async_n=" + encodeURIComponent(maxn.value.trim());
    [["closure-min-indep","min_indep_per_point"],["closure-min-ratio","min_indep_ratio"],
     ["closure-min-sessions","min_sessions"],["closure-min-hours","min_session_hours"]].forEach(([id, k]) => {
      const el = document.getElementById(id); const v = el && el.value.trim();
      if (v) query += "&" + k + "=" + encodeURIComponent(v);
    });
    document.getElementById("report-html").href = "/api/report" + query + "&format=html";
    document.getElementById("report-md").href = "/api/report" + query + "&format=md";
    document.getElementById("report-docx").href = "/api/report" + query + "&format=docx";
    const pdfLink = document.getElementById("report-pdf");
    if (pdfLink) pdfLink.href = "/api/report" + query + "&format=pdf";
  }

  async function switchScenario(scenarioId, opts) {
    const keepView = !!(opts && opts.keepView);
    const select = document.getElementById("scenario-select");
    const previous = state.selectedScenario;
    select.disabled = true;
    document.getElementById("scenario-meta").textContent = "正在切换方案…";
    try {
      const payload = await getJSON("/api/scenario/" + encodeURIComponent(scenarioId) + designConf().replace("&", "?"));
      const layers = await getJSON("/api/layers?terrain=false&scenario=" + encodeURIComponent(scenarioId) + designConf());
      state.selectedScenario = scenarioId;
      state.project.selected_scenario = scenarioId;
      state.project.summary = payload.summary;
      state.project.points = payload.points;
      state.project.observations = payload.observations;
      state.project.visibility = payload.visibility;
      state.project.analysis = payload.analysis;
      state.project.network = payload.network;
      state.project.snapshot_hash = payload.snapshot_hash;
      state.layers = layers;
      state.lastPayload = payload;
      renderTopStats(payload.summary, payload.scenario);
      applyScenarioLayers(layers);
      await refreshXYZ();
      if (!keepView) fitScenarioView(payload.points, 6);
      updateReportLinks();
      document.getElementById("status-mode").textContent =
        "方案：" + payload.scenario.name + " · v" + payload.scenario.version;
      if (!keepView) resetInspector();
      window.ctrlnetScenarioReady = scenarioId;
      window.ctrlnetDesignLevel = payload.analysis && payload.analysis.confidence;
      return payload;
    } catch (error) {
      state.selectedScenario = previous;
      if (previous) select.value = previous;
      showError("方案切换失败：" + error.message);
      throw error;
    } finally {
      select.disabled = false;
    }
  }

  function bindButtons() {
    document.getElementById("reload-registration").addEventListener("click", function () {
      document.getElementById("registration-status").textContent = "重新载入示例影像并配准…";
      loadRegistration().catch(function (error) { showError(error.message); });
    });
    document.getElementById("scenario-select").addEventListener("change", function (event) {
      switchScenario(event.target.value).catch(function () { /* 已提示 */ });
    });
  }

  let xyzMap, xyzBase, xyzLayers = {}, xyzWatch, xyzGeneration = 0, activeBasemap = "offline";
  // DEM hillshade on top of imagery/road tiles is a translucent overlay; as its own base it stays opaque.
  function demOverlayOpacity() {
    if (activeBasemap === "warped-dem") return .85;
    const slider = document.getElementById("dem-overlay-opacity");
    const value = slider ? Number(slider.value) : 35;
    return Number.isFinite(value) ? Math.min(1, Math.max(0, value / 100)) : .35;
  }
  async function refreshXYZ() {
    if (!xyzMap || document.getElementById("dashboard-basemap").value === "offline") return;
    const sid = state.selectedScenario;
    const data = await getJSON("/api/layers/geographic?scenario=" + encodeURIComponent(sid) + designConf());
    if (sid !== state.selectedScenario) return;
    Object.values(xyzLayers).forEach(layer => xyzMap.removeLayer(layer));
    xyzLayers = {};
    data.layers.filter(layer => ["points", "observations", "ellipses", "contours"].includes(layer.id)).forEach(layer => {
      const group = L.geoJSON(layer.geojson, {
        style: layer.id === "contours" ? styleContours : layer.id === "observations" ? styleObservations : layer.id === "ellipses" ? styleEllipses : undefined,
        pointToLayer: (feature, latlng) => L.circleMarker(latlng, {pane:"pointPane", radius:6, fillOpacity:.9, color:feature.properties.fixed ? "#f59e0b" : "#22c55e"}),
        onEachFeature: (feature, item) => item.bindPopup(layer.id === "points" ? pointPopup(feature.properties) : layer.id === "observations" ? observationPopup(feature.properties) : esc(layer.title || "误差椭圆（放大）"))
      });
      // 样式中的原米制 pane 在此地图也创建，保持原有颜色。
      xyzLayers[layer.id] = group;
      if (document.getElementById("lyr-" + layer.id).checked) group.addTo(xyzMap);
    });
    data.warps.forEach(item => {
      const image = L.imageOverlay(item.url, item.bounds, {opacity:item.id === "scan" ? .48 : demOverlayOpacity(), pane:item.id === "scan" ? "scanPane" : "hillshadePane"});
      xyzLayers[item.id] = image;
      if (document.getElementById("lyr-" + item.id).checked) image.addTo(xyzMap);
    });
    window.ctrlnetXYZ = {map:xyzMap, layers:xyzLayers, data};
    const bounds = xyzLayers.points.getBounds();
    if (bounds.isValid()) xyzMap.fitBounds(bounds.pad(.3), {maxZoom:17});
  }

  async function setupDashboardBasemaps() {
    const B = window.CtrlnetBasemaps;
    const select = document.getElementById("dashboard-basemap");
    const status = document.getElementById("dashboard-basemap-status");
    const licence = document.getElementById("dashboard-basemap-licence");
    const overlayRow = document.getElementById("dem-overlay-row");
    const opacity = document.getElementById("dem-overlay-opacity");
    const quick = Array.from(document.querySelectorAll("#basemap-quick [data-basemap]"));
    const scope = B.scopeFor("project", state.project);
    const [config, tiles, projectSourceList] = await Promise.all([getJSON("/api/basemaps"), getJSON("/api/tiles"),
      getJSON("/api/project/basemap/sources").catch(() => ({sources: []}))]);
    const sources = {"warped-dem":{label:"离线 DEM 晕渲 · EPSG:3857（重投影）", short_label:"DEM", kind:"dem"}};
    select.textContent = "";
    const offlineGroup = document.createElement("optgroup"); offlineGroup.label = "离线（无需网络）";
    const onlineGroup = document.createElement("optgroup"); onlineGroup.label = "在线实景 / 地图（需联网）";
    const noDem = state.project && state.project.summary && state.project.summary.dem && state.project.summary.dem.available === false;
    const warpedOption = new Option(sources["warped-dem"].label + (noDem ? "（无 DEM）" : ""), "warped-dem");
    warpedOption.disabled = !!noDem;
    offlineGroup.append(new Option(noDem ? "离线平面视图（无 DEM，默认）" : "离线 DEM（默认）", "offline"), warpedOption);
    tiles.resources.forEach(resource => {
      const m = resource.metadata, id = "mbtiles:" + resource.name;
      sources[id] = {url:"/tiles/" + encodeURIComponent(resource.name) + "/{z}/{x}/{y}.png", kind:"mbtiles",
        label:"离线 MBTiles · " + resource.name, attribution:esc(m.attribution || ("本地 MBTiles · " + resource.name)),
        licence_note:m.attribution || "本地影像；使用前请核对来源许可",
        minNativeZoom:B.mbtilesMinNativeZoom(m), maxNativeZoom:Number(m.maxzoom || 18), bounds:B.parseBounds(m.bounds)};
      offlineGroup.append(new Option(sources[id].label + " · " + m.bounds + " · z" + m.minzoom + "–" + m.maxzoom, id));
    });
    config.sources.forEach(source => {sources[source.id] = source; onlineGroup.append(new Option(source.label, source.id));});
    // Project sources (user XYZ / WMTS): fetched through the server, so the upstream URL and key never reach the page.
    const projectGroup = document.createElement("optgroup"); projectGroup.label = "项目影像来源（经本机服务中转）";
    let projectIds = [];
    function syncProjectSources(entries) {
      const wasActive = projectIds.includes(activeBasemap) || (activeBasemap && !sources[activeBasemap] && activeBasemap !== "offline");
      projectIds.forEach(sid => { delete sources[sid]; });
      projectGroup.textContent = ""; projectIds = [];
      (entries || []).forEach(source => { sources[source.id] = source; projectIds.push(source.id); projectGroup.append(new Option(source.label, source.id)); });
      projectGroup.hidden = !projectIds.length;
      if (wasActive && typeof activate === "function" && select.options.length) activate(sources[activeBasemap] ? activeBasemap : "offline");
    }
    select.append(offlineGroup, onlineGroup, projectGroup);
    syncProjectSources(projectSourceList.sources);
    quick.forEach(button => { if (button.dataset.basemap !== "offline" && !sources[button.dataset.basemap]) button.hidden = true; });
    const tsHost = document.getElementById("tile-sources-panel");
    if (window.CtrlnetTileSources && tsHost) {
      window.ctrlnetTileSources = window.CtrlnetTileSources.mount(tsHost, {
        base: "/api/project/basemap", initial: projectSourceList, exportable: true, onChange: syncProjectSources,
        getBounds: () => {
          if (!xyzMap) return null;
          const b = xyzMap.getBounds();
          return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
        },
      });
    }

    const pref = B.mergePreference(B.loadPreference(scope), state.project.basemap_preference);
    const persist = B.makePersister(scope, "/api/project/basemap", (ok, message) => {
      window.ctrlnetBasemapSaved = {ok: ok, message: message, at: Date.now()};
      if (!ok) console.warn("底图选择未写入工程文件（仅保存在浏览器）：" + message);
    });
    if (Number.isFinite(Number(pref.demOpacity))) opacity.value = String(pref.demOpacity);
    document.getElementById("dem-overlay-value").textContent = opacity.value + "%";

    function setQuick(id) {
      quick.forEach(button => {
        const on = button.dataset.basemap === id;
        button.classList.toggle("active", on); button.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    function stopWatch() { if (xyzWatch) { xyzWatch.cancel(); xyzWatch = null; } }

    async function activate(id, opts) {
      const options = opts || {};
      if (id !== "offline" && !sources[id]) id = "offline";
      const generation = ++xyzGeneration;
      stopWatch();
      if (xyzBase) { xyzMap.removeLayer(xyzBase); xyzBase = null; }
      activeBasemap = id;
      select.value = id;
      setQuick(id);
      if (options.user) persist({basemap: id});
      window.ctrlnetBasemap = {id: id, state: "loading", failure: options.failure || null};
      const source = sources[id];
      B.renderLicence(licence, source && source.licence_note ? source : null);
      overlayRow.hidden = id === "offline" || id === "warped-dem";
      document.getElementById("map").style.visibility = id === "offline" ? "visible" : "hidden";
      document.getElementById("xyz-map").style.display = id === "offline" ? "none" : "block";
      ["lyr-gcp", "offline-tiles", "reload-registration"].forEach(key => {
        const node = document.getElementById(key);
        if (node) {node.disabled = id !== "offline"; node.title = id !== "offline" ? "请切回离线 DEM 使用" : "";}
      });
      document.getElementById("profile-mode").textContent = id === "offline" ? "点击两点" : "XYZ 点击两点采样原 DEM";
      const crs = "工程 " + state.project.summary.crs;
      if (id === "offline") {
        status.textContent = (options.failure ? options.failure + "；" : "") + crs + (state.hasDem === false
          ? " · 平面视图 / CRS.Simple（无 DEM）；剖面、等高线不可用"
          : " · DEM / CRS.Simple；剖面、等高线、配准可用");
        window.ctrlnetBasemap.state = "ready";
        map.invalidateSize(); return;
      }
      if (!xyzMap) {
        xyzMap = L.map("xyz-map", {zoomControl:false});
        xyzMap.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
        L.control.zoom({position:"bottomright"}).addTo(xyzMap);
        L.control.scale({position:"bottomleft", metric:true, imperial:false}).addTo(xyzMap);
        ["hillshadePane", "scanPane", "contourPane", "obsPane", "ellipsePane", "pointPane"].forEach((name, i) => { xyzMap.createPane(name).style.zIndex = 410 + i; });
        let picks = [];
        xyzMap.on("click", async event => {
          picks.push(event.latlng);
          if (picks.length !== 2) return;
          const pair = picks; picks = [];
          try {
            const query = pair.map(p => p.lng + "," + p.lat);
            const data = await getJSON("/api/profile/geographic?start=" + query[0] + "&end=" + query[1]);
            if (xyzLayers.profile) xyzMap.removeLayer(xyzLayers.profile);
            xyzLayers.profile = L.polyline(pair, {color:"#fbbf24", weight:4}).addTo(xyzMap);
            document.getElementById("profile-chart").innerHTML = chartSVG(data);
            renderProfileSummary(data); window.lastProfile = data;
            document.getElementById("profile-mode").textContent = "XYZ 剖面已绘制（原 DEM 采样）";
          } catch (err) {showError(err.message);}
        });
      }
      xyzMap.invalidateSize();
      let note = crs + " → EPSG:3857（WGS84 显示）；DEM/扫描图 warp（最大1536像素，服务缓存）可作半透明叠加；等高线重投影；XYZ 两点剖面可用。";
      status.textContent = (options.failure ? options.failure + "；" : "") + "正在加载 " + source.label + "… " + note;
      async function failed(reason) {
        if (generation !== xyzGeneration) return;
        if (source.proxied && source.probe_url) {  // ask the server why (timeout / key / 404 / licence …) instead of a bare "tile error"
          try {
            const c = xyzMap.getCenter();
            const resp = await fetch(source.probe_url, {method: "POST", headers: {"Content-Type": "application/json"},
              body: JSON.stringify({lon: c.lng, lat: c.lat, z: Math.max(source.minNativeZoom, Math.min(source.maxNativeZoom, Math.round(xyzMap.getZoom())))})});
            const probe = await resp.json();
            if (probe && probe.ok === false && probe.failure) reason = probe.failure.message;
          } catch (err) { /* keep the generic reason */ }
          if (generation !== xyzGeneration) return;
        }
        const message = source.label + " 瓦片未加载（" + reason + "）";
        // Online imagery falls back to a covering local MBTiles first, then to the offline DEM.
        const next = source.kind === "mbtiles" ? "offline" : B.pickOfflineFallback(tiles.resources, xyzMap.getBounds());
        activate(next, {failure: message + "，已回退" + (next === "offline" ? "离线 DEM" : "本地 MBTiles")});
      }
      try {
        await refreshXYZ();
        if (generation !== xyzGeneration) return;
        note += " 缓存 " + window.ctrlnetXYZ.data.warps.map(w => w.id + ":" + w.cache).join(" / ");
        if (xyzLayers.hillshade) xyzLayers.hillshade.setOpacity(demOverlayOpacity());
        if (id === "warped-dem") {
          if (!xyzLayers.hillshade) return failed("该工程未配置 DEM");
          xyzLayers.hillshade.addTo(xyzMap);
          status.textContent = "离线 DEM 晕渲（重投影）已加载 · " + note;
          window.ctrlnetBasemap.state = "ready";
          return;
        }
        if (source.bounds) {
          const b = source.bounds, coverage = L.latLngBounds([[b[1],b[0]],[b[3],b[2]]]);
          if (!coverage.intersects(xyzMap.getBounds())) return failed("MBTiles 不覆盖当前测区");
        }
        const layerOptions = {minNativeZoom:source.minNativeZoom, maxNativeZoom:source.maxNativeZoom, maxZoom:20, attribution:source.attribution};
        if (source.subdomains) layerOptions.subdomains = source.subdomains;
        xyzBase = L.tileLayer(source.url, layerOptions);
        const prefix = options.failure ? options.failure + "；" : "";
        xyzWatch = B.watchTiles(xyzBase, {
          onLoading: () => { if (generation === xyzGeneration) status.textContent = prefix + "正在加载 " + source.label + "… " + note; },
          onOk: stats => {
            if (generation !== xyzGeneration) return;
            status.textContent = prefix + source.label + " · 当前视窗 " + stats.loaded + " 个瓦片已加载 · " + note;
            window.ctrlnetBasemap = {id: id, state: "ready", loaded: stats.loaded, errors: 0, failure: options.failure || null};
          },
          onPartial: stats => {
            if (generation !== xyzGeneration) return;
            status.textContent = prefix + source.label + (stats.timedOut ? " · 加载超时，已加载 " + stats.loaded + " 个瓦片，其他请求尚未完成" : " · 部分瓦片失败（" + stats.errors + "/" + stats.total + "），其余已加载") + (source.proxied ? " · 在“影像来源”面板点“探测”查看失败原因" : "") + " · " + note;
            window.ctrlnetBasemap = {id: id, state: "partial", loaded: stats.loaded, errors: stats.errors, timedOut: !!stats.timedOut, failure: options.failure || null};
          },
          onFail: reason => failed(reason),
        });
        xyzBase.addTo(xyzMap);
      } catch (err) { failed(err.message); }
    }
    select.addEventListener("change", () => activate(select.value, {user: true}));
    quick.forEach(button => button.addEventListener("click", () => activate(button.dataset.basemap, {user: true})));
    opacity.addEventListener("input", () => {
      document.getElementById("dem-overlay-value").textContent = opacity.value + "%";
      if (xyzLayers.hillshade && activeBasemap !== "warped-dem") xyzLayers.hillshade.setOpacity(demOverlayOpacity());
      persist({demOpacity: Number(opacity.value)});
    });
    ["points", "observations", "ellipses", "hillshade", "contours", "scan"].forEach(id => document.getElementById("lyr-" + id).addEventListener("change", event => {
      if (xyzLayers[id] && xyzMap) { if (event.target.checked) xyzLayers[id].addTo(xyzMap); else xyzMap.removeLayer(xyzLayers[id]); }
    }));
    const saved = pref.basemap && (pref.basemap === "offline" || sources[pref.basemap]) ? pref.basemap : "offline";
    activate(saved);
  }

  function setupVersionList() {
    const base = document.getElementById("compare-base"), list = document.getElementById("version-list");
    list.innerHTML = "<h3>方案版本 / 父链接</h3>";
    state.scenarios.forEach(item => {
      base.add(new Option(item.name + " · v" + item.version, item.id));
      const row = document.createElement("div"), open = document.createElement("button");
      open.textContent = item.name + " · v" + item.version;
      open.onclick = () => {document.getElementById("scenario-select").value = item.id; switchScenario(item.id).catch(() => {});};
      row.className = "version-row";
      open.className = "version-open";
      const lineage = document.createElement("div");
      lineage.className = "version-lineage";
      lineage.append(document.createTextNode("父版本 · "));
      row.append(open, lineage);
      if (item.parent_id) {
        const parent = document.createElement("button"); parent.textContent = item.parent_id;
        parent.onclick = () => {document.getElementById("scenario-select").value = item.parent_id; switchScenario(item.parent_id).catch(() => {});};
        lineage.append(parent);
      } else lineage.textContent = "根版本";
      list.append(row);
    });
    document.getElementById("compare-versions").onclick = async () => {
      const node = document.getElementById("version-comparison"); node.textContent = "正在计算比较…";
      try {
        const result = await getJSON("/api/scenarios/compare?base=" + encodeURIComponent(base.value) + "&candidate=" + encodeURIComponent(state.selectedScenario));
        node.textContent = "快照 " + result.base_hash + " → " + result.candidate_hash + "\n" + result.summary;
      } catch (err) {node.textContent = "比较失败：" + err.message;}
    };
  }

  function setupHybridDesign() {
    const btn = document.getElementById("hybrid-design-run");
    if (!btn) return;
    const box = document.getElementById("hybrid-design-result");
    const status = document.getElementById("measured-status");
    const f = (v, d) => (v === null || v === undefined || !Number.isFinite(Number(v))) ? "—" : Number(v).toFixed(d);
    const labels = {distance: "距离", angle: "角度", azimuth: "方位角", direction: "方向", leveling: "水准高差", gnss3d: "GNSS 三维基线"};
    function cell(tr, text, cls) {
      const td = document.createElement("td"); td.textContent = text; if (cls) td.className = cls; tr.appendChild(td);
    }
    btn.addEventListener("click", async () => {
      const zeta = document.getElementById("measured-zeta").value;
      const url = "/api/design/hybrid?scenario=" + encodeURIComponent(state.selectedScenario) + "&zeta=" + encodeURIComponent(zeta);
      btn.disabled = true; status.textContent = "正在计算联合设计精度…"; window.ctrlnetHybridDesign = null;
      try {
        const res = await fetch(url);
        const data = await res.json();
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : res.statusText);
        const s = data.summary, dl = document.getElementById("hybrid-design-summary");
        dl.innerHTML = "";
        const row = (k, v) => { const dt = document.createElement("dt"), dd = document.createElement("dd"); dt.textContent = k; dd.textContent = v; dl.append(dt, dd); };
        const h = document.createElement("dt"); h.className = "measured-section"; h.textContent = "联合设计（先验，平面 + 水准 + GNSS）";
        dl.append(h, document.createElement("dd"));
        row("观测 / 多余观测", s.n_observations + "（" + s.n_rows + " 行） / " + s.dof);
        row("CRS / ζ 模型", (data.crs || "—") + " / " + data.zeta_model);
        row("最大 σE / σN / mp", f(s.max_sigma_E_mm, 2) + " / " + f(s.max_sigma_N_mm, 2) + " / " + f(s.max_mp_mm, 2) + " mm");
        row("最大 σH", f(s.max_sigma_H_mm, 2) + " mm");
        row("最小 r_i", f(s.min_r_i, 3));
        if (s.delta0 !== undefined && s.delta0 !== null) row("δ0 / λ0", f(s.delta0, 3) + " / " + f(data.lambda0, 3) + "（α=" + f(s.alpha, 3) + "，功效 " + f(s.power, 2) + "）");
        if (s.max_external_mm !== undefined && s.max_external_mm !== null) row("外部可靠性最大影响", f(s.max_external_mm, 1) + " mm");
        Object.keys(s.max_mdb_by_kind || {}).forEach(k => row("最大 MDB · " + (labels[k] || k), f(s.max_mdb_by_kind[k], 1) + (["angle", "azimuth", "direction"].includes(k) ? "″" : " mm")));
        (data.zeta || []).forEach(z => row("σ " + z.name, f(z.sigma, 4)));
        const pts = document.getElementById("hybrid-design-points"); pts.innerHTML = "";
        data.points.forEach(p => {
          const tr = document.createElement("tr");
          cell(tr, p.name + (p.fixed || p.fixed_3d ? "（固定）" : ""));
          cell(tr, p.sigma_E_mm === undefined ? "—" : f(p.sigma_E_mm, 2) + " / " + f(p.sigma_N_mm, 2), "num");
          cell(tr, f(p.mp_mm, 2), "num");
          cell(tr, p.fixed_h ? "固定" : f(p.sigma_H_mm, 2), "num");
          pts.appendChild(tr);
        });
        const obs = document.getElementById("hybrid-design-obs"); obs.innerHTML = "";
        data.observations.forEach(o => {
          const tr = document.createElement("tr"), u = o.unit === "arcsec" ? "″" : " mm";
          cell(tr, o.id + " " + o.label);
          if (o.kind === "gnss3d") {  // compact: worst component; X/Y/Z in the tooltip
            cell(tr, f(Math.max(...o.sigma_xyz), 1) + u, "num");
            cell(tr, f(o.r_i, 3), "num");
            cell(tr, o.mdb === null ? "—" : f(o.mdb, 1) + u, "num");
            cell(tr, o.external_max_norm_mm == null && o.external_max_mm == null ? "—" : f(o.external_max_norm_mm != null ? o.external_max_norm_mm : o.external_max_mm, 1), "num");
            tr.title = "X/Y/Z  σ " + o.sigma_xyz.map(v => f(v, 1)).join("/") + " mm · r " + o.r_xyz.map(v => f(v, 3)).join("/") +
              " · MDB " + o.mdb_xyz.map(v => f(v, 1)).join("/") + " mm"
              + (o.external_point ? " · 外部影响点 " + o.external_point : "");
          } else {
            cell(tr, f(o.sigma, 2) + u, "num"); cell(tr, f(o.r_i, 3), "num"); cell(tr, o.mdb === null ? "—" : f(o.mdb, 1) + u, "num");
            cell(tr, o.external_max_norm_mm == null && o.external_max_mm == null ? "—" : f(o.external_max_norm_mm != null ? o.external_max_norm_mm : o.external_max_mm, 1), "num");
          }
          if (o.r_i < 0.1) tr.className = "weak";
          obs.appendChild(tr);
        });
        document.getElementById("hybrid-design-md").href = url + "&format=md";
        box.hidden = false;
        status.textContent = "联合设计完成：多余观测 " + s.dof + "，最小 r_i " + f(s.min_r_i, 3);
        window.ctrlnetHybridDesign = data;
      } catch (err) {
        box.hidden = true; status.textContent = "联合设计失败：" + err.message; window.ctrlnetHybridDesign = {error: err.message};
      } finally { btn.disabled = false; }
    });
  }

  function setupGeoid() {
    const status = document.getElementById("geoid-status");
    if (!status) return;
    const f = (v, d) => (v === null || v === undefined || !Number.isFinite(Number(v))) ? "—" : Number(v).toFixed(d);
    function show(data) {
      window.ctrlnetGeoid = data;
      if (!data.grid) { status.textContent = "未导入格网（ζ 模型“格网”需要先导入）"; return; }
      const g = data.grid, pts = (data.points || []).filter(p => p.zeta_m !== null);
      const z = pts.map(p => p.zeta_m);
      status.textContent = "格网 " + (g.name || "—") + "（" + g.format + "）" + g.nrows + "×" + g.ncols + " 节点，间距 " +
        f(g.dlat_deg * 60, 2) + "′×" + f(g.dlon_deg * 60, 2) + "′；范围 " + f(g.lat_min, 3) + "…" + f(g.lat_max, 3) + "°N, " +
        f(g.lon_min, 3) + "…" + f(g.lon_max, 3) + "°E\n" +
        "工程点 " + pts.length + "/" + (data.points || []).length + " 可内插，ζ " + (z.length ? f(Math.min(...z), 3) + " … " + f(Math.max(...z), 3) + " m" : "—") +
        (data.imported_from ? "\n来源文件 " + data.imported_from.file : "");
    }
    async function refresh() {
      try { show(await getJSON("/api/geoid")); } catch (err) { status.textContent = "读取格网失败：" + err.message; }
    }
    function toBase64(buf) {
      const bytes = new Uint8Array(buf); let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      return btoa(bin);
    }
    document.getElementById("geoid-import-run").addEventListener("click", async () => {
      const file = document.getElementById("geoid-file").files[0];
      if (!file) { status.textContent = "请选择格网文件"; return; }
      status.textContent = "正在导入 " + file.name + "…";
      try {
        const resp = await fetch("/api/geoid", {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({filename: file.name, format: document.getElementById("geoid-format").value,
            margin_deg: Number(document.getElementById("geoid-margin").value || 0.1), data_b64: toBase64(await file.arrayBuffer())})});
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || resp.statusText);
        show(data);
      } catch (err) { status.textContent = "导入失败：" + err.message; window.ctrlnetGeoid = {error: err.message}; }
    });
    document.getElementById("geoid-clear").addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/geoid", {method: "DELETE"});
        show(await resp.json());
      } catch (err) { status.textContent = "清除失败：" + err.message; }
    });
    refresh();
  }

  function setupGridshift() {
    const status = document.getElementById("gridshift-status");
    if (!status) return;
    const f = (v, d) => (v === null || v === undefined || !Number.isFinite(Number(v))) ? "—" : Number(v).toFixed(d);
    const previewBtn = document.getElementById("gridshift-preview-run");
    function show(data) {
      window.ctrlnetGridshift = data;
      previewBtn.disabled = !data.grid;
      if (!data.grid) { status.textContent = "未导入水平格网"; return; }
      const g = data.grid, pts = data.points || [], ok = pts.filter(p => !p.error);
      const used = {};
      ok.forEach(p => { used[p.subgrid] = (used[p.subgrid] || 0) + 1; });
      status.textContent = "格网 " + (g.name || "—") + "（" + g.format + "）：" + g.subgrid_count + " 个子格网（顶层 " + g.top_level +
        "，最大嵌套 " + g.max_depth + "），" + g.nodes + " 节点；范围 " + f(g.lat_min, 3) + "…" + f(g.lat_max, 3) + "°, " +
        f(g.lon_min, 3) + "…" + f(g.lon_max, 3) + "°" +
        (g.meta && (g.meta.system_from || g.meta.system_to) ? "\n" + (g.meta.system_from || "?") + " → " + (g.meta.system_to || "?") : "") +
        (g.meta && g.meta.TIFFTAG_IMAGEDESCRIPTION ? "\n" + g.meta.TIFFTAG_IMAGEDESCRIPTION : "") +
        "\n工程点 " + ok.length + "/" + pts.length + " 在格网内；所用子格网：" + Object.entries(used).map(([k, v]) => k + " " + v + " 点").join("，") +
        (data.imported_from ? "\n来源文件 " + data.imported_from.file : "");
    }
    async function refresh() {
      try { show(await getJSON("/api/gridshift")); } catch (err) { status.textContent = "读取水平格网失败：" + err.message; }
    }
    function toBase64(buf) {
      const bytes = new Uint8Array(buf); let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      return btoa(bin);
    }
    document.getElementById("gridshift-import-run").addEventListener("click", async () => {
      const file = document.getElementById("gridshift-file").files[0];
      if (!file) { status.textContent = "请选择格网文件"; return; }
      status.textContent = "正在导入 " + file.name + "…";
      try {
        const resp = await fetch("/api/gridshift", {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({filename: file.name, format: document.getElementById("gridshift-format").value,
            margin_deg: Number(document.getElementById("gridshift-margin").value || 0.1), data_b64: toBase64(await file.arrayBuffer())})});
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || resp.statusText);
        show(data);
      } catch (err) { status.textContent = "导入失败：" + err.message; window.ctrlnetGridshift = {error: err.message}; }
    });
    document.getElementById("gridshift-clear").addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/gridshift", {method: "DELETE"});
        show(await resp.json());
        document.getElementById("gridshift-table").hidden = true;
      } catch (err) { status.textContent = "清除失败：" + err.message; }
    });
    previewBtn.addEventListener("click", async () => {
      previewBtn.disabled = true;
      try {
        const resp = await fetch("/api/gridshift/preview", {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({inverse: document.getElementById("gridshift-inverse").checked,
            target_crs: document.getElementById("gridshift-target-crs").value.trim() || null})});
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || resp.statusText);
        const body = document.getElementById("gridshift-rows"); body.textContent = "";
        data.rows.forEach(r => {
          const tr = document.createElement("tr");
          [r.name, r.subgrid, f(r.dlat_arcsec, 4) + " / " + f(r.dlon_arcsec, 4), f(r.shift_m, 3), f(r.dE_m, 3) + " / " + f(r.dN_m, 3)].forEach(t => {
            const td = document.createElement("td"); td.textContent = t; tr.append(td); });
          body.append(tr);
        });
        document.getElementById("gridshift-table").hidden = false;
        const rec = data.record;
        status.textContent = (rec.direction === "inverse" ? "反算" : "正算") + "预览：" + data.rows.length + " 点，" + rec.source_crs + " → " +
          rec.target_crs + "，最大格网位移（地面）" + f(data.max_horizontal_shift_m, 3) + " m（未写入工程；高程不变）" +
          (rec.gnss3d_baselines ? "，GNSS 基线 " + rec.gnss3d_baselines + " 条" : "") +
          (data.warnings.length ? "\n⚠ " + data.warnings.join("\n⚠ ") : "");
        window.ctrlnetGridshiftPreview = data;
      } catch (err) {
        status.textContent = "预览失败：" + err.message; window.ctrlnetGridshiftPreview = {error: err.message};
      } finally { previewBtn.disabled = false; }
    });
    refresh();
  }

  function setupMeasured() {
    setupHybridDesign();
    setupGeoid();
    setupGridshift();
    const run = document.getElementById("measured-run");
    ["measured-global-alpha", "measured-max-remove", "measured-model", "measured-zeta", "measured-leveling-datum", "measured-quasi-stable", "measured-tolerance", "measured-confidence", "measured-vce", "measured-vce-reference", "measured-vce-minred", "measured-reliab-alpha", "measured-reliab-power", "measured-joint-snooping", "measured-repeats", "measured-repeats-rho", "measured-repeats-lev", "measured-repeats-dist", "measured-repeats-instr", "measured-repeats-trig", "measured-repeats-zen", "measured-repeats-trig-grade"].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("change", updateReportLinks);
    });
    const status = document.getElementById("measured-status");
    const box = document.getElementById("measured-result");
    document.getElementById("measured-confidence").addEventListener("change", async () => {
      // dashboard design overlay + popups at the new level, then the panel's current ellipse source again
      window.ctrlnetDesignLevelReady = false;
      const source = box.hidden ? "" : box.dataset.source;
      try {
        await switchScenario(state.selectedScenario, {keepView: true});
        const btn = document.getElementById(source === "design" ? "design-ellipse-run" : "measured-run");
        if (source === "design" || source === "measured") {
          btn.click();
          for (let i = 0; i < 1200 && btn.disabled; i++) await new Promise(r => setTimeout(r, 50));
        }
      } catch (err) {
        // switchScenario already reported the error
      } finally {
        window.ctrlnetDesignLevelReady = true;
      }
    });
    const fmt = (v, d) => (v === null || v === undefined || !Number.isFinite(Number(v))) ? "—" : Number(v).toFixed(d);
    function query(extra) {
      return "/api/adjust/measured?scenario=" + encodeURIComponent(state.selectedScenario) +
        "&test=" + encodeURIComponent(document.getElementById("measured-test").value) +
        "&global_alpha=" + encodeURIComponent(document.getElementById("measured-global-alpha").value) +
        (document.getElementById("measured-max-remove").value.trim() !== ""
          ? "&max_remove=" + encodeURIComponent(document.getElementById("measured-max-remove").value.trim()) : "") +
        "&robust=" + encodeURIComponent(document.getElementById("measured-robust").value) + robustParams() + vceQuery() +
        "&model=" + encodeURIComponent(document.getElementById("measured-model").value) +
        "&zeta=" + encodeURIComponent(document.getElementById("measured-zeta").value) +
        (function(){ const d=document.getElementById("measured-leveling-datum");
          const q=document.getElementById("measured-quasi-stable");
          let s=""; if (d && d.value && d.value!=="auto") s+="&leveling_datum="+encodeURIComponent(d.value);
          if (q && q.value.trim()) s+="&quasi_stable="+encodeURIComponent(q.value.trim()); return s; })() +
        (document.getElementById("measured-tolerance").value.trim()
          ? "&tolerance=" + encodeURIComponent(document.getElementById("measured-tolerance").value.trim()) : "") +
        reliabQuery() + jointQuery() + repeatsQuery() +
        confQuery() + (extra || "");
    }
    function repeatsQuery() {
      const r = repeatsSettings();
      return r ? "&repeats=" + encodeURIComponent(r) : "";
    }
    function renderRepeats(rep, host0) {
      const host = host0 || document.getElementById("measured-repeats-detail");
      host.textContent = "";
      host.hidden = !rep;
      if (!rep) return;
      const det = document.createElement("details"); det.className = "measured-vce-block"; det.open = true;
      const sum = document.createElement("summary");
      const modeTxt = {individual: "逐条入平差", mean: "取均值后入平差", identify: "仅识别统计"}[rep.mode] || rep.mode;
      sum.textContent = "往返 / 对向 / 重复观测 · " + modeTxt + "：" + rep.n_groups + " 组，" + rep.n_flagged + " 组超限；观测行 " + rep.n_rows_before + " → " + rep.n_rows_after;
      det.append(sum);
      (rep.rules || []).forEach(t => { const p = document.createElement("p"); p.className = "measured-hint"; p.textContent = t; det.append(p); });
      (rep.notes || []).forEach(t => { const p = document.createElement("p"); p.className = "measured-hint fail"; p.textContent = "注意：" + t; det.append(p); });
      if ((rep.groups || []).length) {
        const tbl = document.createElement("table"); tbl.className = "measured-table repeats-groups";
        const thead = document.createElement("thead"), hr = document.createElement("tr");
        ["组", "族", "点对", "观测", "往/返", "较差 mm", "限差 mm", "判定", "均值 σ mm"].forEach(h => { const th = document.createElement("th"); th.textContent = h; hr.append(th); });
        thead.append(hr); tbl.append(thead);
        const tb = document.createElement("tbody");
        rep.groups.forEach(g => {
          const st = g.stats || {};
          const checks = Object.entries(st.checks || {}).filter(([k, c]) => c.value_mm !== null && c.value_mm !== undefined);
          const lines = checks.length ? checks : [["", {value_mm: st.opposite_diff_mm !== undefined ? st.opposite_diff_mm : st.spread_mm, limit_mm: null, ok: null}]];
          lines.forEach(([name, c]) => {
            const tr = document.createElement("tr"); tr.dataset.group = g.id;
            tr.className = c.ok === false ? "flagged" : (c.ok ? "ok" : "");
            [g.id, g.family, g.pair.join("–"), g.rows.join(", "), st.n_forward + "/" + st.n_back, fmt(c.value_mm, 2),
             c.limit_mm === null || c.limit_mm === undefined ? "—" : fmt(c.limit_mm, 2),
             c.ok === null || c.ok === undefined ? "未设限差" : (c.ok ? "合格" : "超限"),
             g.merged ? fmt(g.merged.sigma_mm, 3) : "—"].forEach(v => { const td = document.createElement("td"); td.textContent = v; tr.append(td); });
            tb.append(tr);
          });
        });
        tbl.append(tb);
        const wrap = document.createElement("div"); wrap.style.overflowX = "auto"; wrap.append(tbl); det.append(wrap);
      }
      (rep.unpaired || []).forEach(u => { const p = document.createElement("p"); p.className = "measured-hint"; p.textContent = "未配对 " + u.family + " " + u.rows.join(", ") + "：" + u.reason; det.append(p); });
      host.append(det);
    }
    const repeatsBtn = document.getElementById("measured-repeats-run");
    if (repeatsBtn) repeatsBtn.addEventListener("click", async () => {
      repeatsBtn.disabled = true;
      try {
        const sel = document.getElementById("measured-repeats");
        const r = await fetch("/api/repeats?scenario=" + encodeURIComponent(state.selectedScenario) + "&repeats=" + encodeURIComponent(repeatsSettings(sel && sel.value ? sel.value : "individual")));
        const body = await r.json();
        if (!r.ok) throw new Error(body.detail || r.statusText);
        renderRepeats(body);
      } catch (err) {
        const host = document.getElementById("measured-repeats-detail");
        host.hidden = false; host.textContent = "识别失败：" + err.message;
      } finally { repeatsBtn.disabled = false; }
    });
    function jointQuery() {
      const j = document.getElementById("measured-joint-snooping");
      return j && j.value && document.getElementById("measured-model").value !== "hybrid" ? "&joint_snooping=" + encodeURIComponent(j.value) : "";
    }
    function reliabQuery() {
      const a = document.getElementById("measured-reliab-alpha"), p = document.getElementById("measured-reliab-power");
      let s = "";
      if (a && String(a.value).trim() !== "") s += "&reliability_alpha=" + encodeURIComponent(String(a.value).trim());
      if (p && String(p.value).trim() !== "") s += "&reliability_power=" + encodeURIComponent(String(p.value).trim());
      return s;
    }
    // variance component estimation (hybrid model only): method, reference group, minimum group redundancy
    function vceQuery() {
      const m = document.getElementById("measured-vce"), mod = document.getElementById("measured-model");
      if (!m || m.value === "none" || !mod || mod.value !== "hybrid") return "";
      const ref = document.getElementById("measured-vce-reference"), mr = document.getElementById("measured-vce-minred");
      let s = "&vce=" + encodeURIComponent(m.value);
      if (ref && ref.value) s += "&vce_reference=" + encodeURIComponent(ref.value);
      if (mr && String(mr.value).trim() !== "") s += "&vce_min_redundancy=" + encodeURIComponent(String(mr.value).trim());
      return s;
    }
    function renderVce(data) {
      const host = document.getElementById("measured-vce-detail");
      host.textContent = "";
      const v = data && data.vce;
      host.hidden = !v;
      if (!v) return;
      const status = {estimated: "已估计", reference: "基准组", low_redundancy: "多余度过小，未估计", negative: "负方差，取下限", floor: "低于下限，取下限", cap: "超过上限，取上限"};
      const det = document.createElement("details"); det.className = "measured-vce-block"; det.open = true;
      const sum = document.createElement("summary");
      sum.textContent = "方差分量估计 · " + (v.method === "helmert" ? "Helmert 严密公式" : "Förstner 迭代式") + "：迭代 " + v.iterations + " 次，" + (v.converged ? "收敛" : "未收敛") +
        (v.reference ? "，基准组 " + (({distance: "距离", angle: "角度", leveling: "水准", gnss3d: "GNSS 基线"})[v.reference] || v.reference) : "，各组全部估计");
      det.append(sum);
      const add = (text, cls) => { const p = document.createElement("p"); p.className = "measured-hint" + (cls ? " " + cls : ""); p.textContent = text; det.append(p); };
      if (v.prior) add("估计前（先验随机模型）：σ̂0 = " + fmt(v.prior.sigma0_hat, 3) + "，χ² " + (v.prior.passed ? "通过" : "拒绝") + "；Baarda 剔除 " + ((v.prior.removed || []).join(", ") || "无"), v.prior.passed ? "pass" : "fail");
      add("因子 f 乘以该组先验方差（f = 1 表示先验精度合适）；σ 因子 = √f。" + (v.reference ? "" : "各组全估计时总 vᵀPv 等于自由度，整体 χ² 必然通过，请看下表各组检验。"));
      const tbl = document.createElement("table"); tbl.className = "measured-table vce-groups";
      const thead = document.createElement("thead"), hr = document.createElement("tr");
      ["组", "行数", "多余度 r（先验权 / 终）", "方差因子 f", "σ 因子", "f 的置信区间", "先验模型组内 χ²", "状态"].forEach(h => { const th = document.createElement("th"); th.textContent = h; hr.append(th); });
      thead.append(hr); tbl.append(thead);
      const tb = document.createElement("tbody");
      (v.groups || []).forEach(g => {
        const tr = document.createElement("tr"); tr.dataset.group = g.group; tr.className = g.status === "estimated" || g.status === "reference" ? "ok" : "flagged";
        const iv = g.factor_interval, gt = g.group_test_initial;
        [g.label, g.n_rows, fmt(g.redundancy_prior, 2) + " / " + fmt(g.redundancy, 2), fmt(g.factor, 4), fmt(g.sigma_factor, 4),
         iv ? "[" + fmt(iv.lower, 3) + ", " + fmt(iv.upper, 3) + "]" : "—",
         gt ? fmt(gt.statistic, 2) + " ∈ [" + fmt(gt.lower, 2) + ", " + fmt(gt.upper, 2) + "] " + (gt.passed ? "通过" : "不通过") : "—",
         status[g.status] || g.status].forEach(text => { const td = document.createElement("td"); td.textContent = text; tr.append(td); });
        tb.append(tr);
      });
      tbl.append(tb);
      const w1 = document.createElement("div"); w1.className = "measured-table-wrap"; w1.append(tbl); det.append(w1);
      const t2 = document.createElement("table"); t2.className = "measured-table vce-history";
      const h2 = document.createElement("thead"), hr2 = document.createElement("tr");
      ["迭代"].concat((v.groups || []).map(g => g.label.split("（")[0] + " f"), ["max|ŝ−1|"]).forEach(h => { const th = document.createElement("th"); th.textContent = h; hr2.append(th); });
      h2.append(hr2); t2.append(h2);
      const b2 = document.createElement("tbody");
      (v.history || []).forEach(h => {
        const tr = document.createElement("tr");
        [h.iteration].concat((v.groups || []).map(g => fmt(h.factors[g.group], 4)), [fmt(h.max_change, 5)])
          .forEach(text => { const td = document.createElement("td"); td.textContent = text; tr.append(td); });
        b2.append(tr);
      });
      t2.append(b2);
      const w2 = document.createElement("div"); w2.className = "measured-table-wrap"; w2.append(t2); det.append(w2);
      (v.rounds || []).forEach(r => add("Baarda 轮 " + r.round + "：估计所用剔除集 " + ((r.removed_before || []).join(", ") || "无") + " → 按缩放协方差重新探测 " + ((r.removed_after || []).join(", ") || "无")));
      (v.notes || []).forEach(n => add(n, "fail"));
      add("顺序：" + (v.order || ""));
      host.append(det);
    }
    function robustParams() {
      let out = "";
      [["k0", "measured-robust-k0"], ["k1", "measured-robust-k1"], ["c", "measured-robust-c"], ["scale", "measured-robust-scale"], ["engine", "measured-robust-engine"]].forEach(([k, id]) => {
        const el = document.getElementById(id), v = el ? String(el.value).trim() : "";
        if (v) out += "&robust_" + k + "=" + encodeURIComponent(v);
      });
      return out;
    }
    // robust (IGG-III / Huber) detail: parameters, per-iteration weight factors, down-weighted / rejected, Baarda comparison
    function renderRobust(sections, labels) {
      const host = document.getElementById("measured-robust-detail");
      host.textContent = "";
      const withRobust = sections.filter(([, d]) => d && d.robust);
      host.hidden = !withRobust.length;
      withRobust.forEach(([type, d]) => {
        const rb = d.robust, igg = rb.method === "igg3";
        const det = document.createElement("details"); det.className = "measured-robust-block"; det.dataset.network = type; det.open = true;
        const sum = document.createElement("summary");
        sum.textContent = "稳健估计 · " + (labels[type] || type) + "：" + (igg ? "IGG-III（k0 " + fmt(rb.k0, 2) + "，k1 " + fmt(rb.k1, 2) + "）" : "Huber（c " + fmt(rb.c, 3) + "）") +
          "，迭代 " + rb.n_iterations + " 次，" + (rb.converged ? "收敛" : "未收敛");
        det.append(sum);
        const add = (text, cls) => { const p = document.createElement("p"); p.className = "measured-hint" + (cls ? " " + cls : ""); p.textContent = text; det.append(p); };
        add("淘汰：" + ((rb.rejected || rb.outliers || []).join(", ") || "无") + "；降权：" + ((rb.downweighted || rb.suspected || []).join(", ") || "无") +
            "；尺度：" + (rb.scale_mode === "mad" ? "1.4826·MAD" : "先验 σ0 = 1") + "；z = v/σ(v)（含多余观测分量 r_i）");
        if (rb.fallback === "huber") add("IGG-III 在两组剔除集之间振荡（粗差摊到共同决定同一参数的观测上），已回退为 Huber 解。", "fail");
        if ((rb.rank_protected || []).length) add("为保持法方程满秩，未剔除：" + rb.rank_protected.join(", "), "fail");
        const c = rb.comparison;
        if (c) {
          add("Baarda 剔除：" + ((c.baarda_removed || []).join(", ") || "无") + "；稳健剔除：" + ((c.robust_rejected || []).join(", ") || "无") + "（" + (c.agree ? "一致" : "不一致") + "）" +
              (c.robust_vs_ls ? "；稳健 − 最小二乘坐标最大差 " + fmt(c.robust_vs_ls.max_mm, 2) + " mm" : "") +
              (c.robust_vs_baarda ? "，稳健 − Baarda 解 " + fmt(c.robust_vs_baarda.max_mm, 2) + " mm" : ""), c.agree ? "pass" : "fail");
        }
        const tbl = document.createElement("table"); tbl.className = "measured-table robust-iterations";
        const thead = document.createElement("thead"), hr = document.createElement("tr");
        ["迭代", "阶段", "max|z|", "最大权变化", "降权", "剔除", "权因子（< 1；0 = 剔除）"].forEach(h => { const th = document.createElement("th"); th.textContent = h; hr.append(th); });
        thead.append(hr); tbl.append(thead);
        const tb = document.createElement("tbody");
        (rb.iterations || []).forEach(h => {
          const fac = h.factors || {}, nrej = h.n_rejected !== undefined ? h.n_rejected : Object.values(fac).filter(v => v <= 1e-9).length;
          const tr = document.createElement("tr");
          [h.iteration, h.phase || rb.method, fmt(h.max_abs_z, 2), fmt(h.max_weight_change, 4), h.n_downweighted !== undefined ? h.n_downweighted : Object.keys(fac).length - nrej, nrej,
            Object.entries(fac).map(([k, v]) => k + "=" + fmt(v, 3)).join(", ") || "—"].forEach(text => { const td = document.createElement("td"); td.textContent = text; tr.append(td); });
          tb.append(tr);
        });
        tbl.append(tb); det.append(tbl);
        const bad = (rb.observations || []).filter(o => o.status !== "ok");
        if (bad.length) {
          const t2 = document.createElement("table"); t2.className = "measured-table robust-weights";
          const h2 = document.createElement("thead"), r2 = document.createElement("tr");
          ["观测", "状态", "最终权因子", "|z| 初始", "|z| 最终", "r_i"].forEach(h => { const th = document.createElement("th"); th.textContent = h; r2.append(th); });
          h2.append(r2); t2.append(h2);
          const b2 = document.createElement("tbody");
          bad.forEach(o => {
            const tr = document.createElement("tr"); tr.className = o.status === "rejected" ? "removed" : "flagged";
            [o.id, o.status === "rejected" ? "剔除" : "降权", fmt(o.weight, 4), fmt(o.z_initial, 2), fmt(o.z_final, 2), fmt(o.redundancy, 3)]
              .forEach(text => { const td = document.createElement("td"); td.textContent = text; tr.append(td); });
            b2.append(tr);
          });
          t2.append(b2); det.append(t2);
        }
        host.append(det);
      });
    }
    function confQuery() {
      return "&confidence=" + encodeURIComponent(document.getElementById("measured-confidence").value);
    }
    const pctOf = e => String(Math.round(Number(e && e.confidence || 0.95) * 10000) / 100);
    // --- error ellipses of the measured result on the map (point + relative; standard / 95 %; exaggeration) ---
    let ellLayer = null;
    function ellipseSets(data) {
      if (data.network_type === "hybrid") return data.ellipses ? [["hybrid", data.ellipses]] : [];
      const types = data.network_types || ["planar"];
      const sets = types.includes("planar") && data.ellipses ? [["planar", data.ellipses]] : [];
      (data.components || []).forEach(c => { if (c.ellipses) sets.push([c.network_type, c.ellipses]); });
      return sets;
    }
    function pointLatLngs() {
      const out = {};
      const group = state.groups.points;
      if (group) group.eachLayer(l => { if (l.feature && l.getLatLng) out[String(l.feature.properties.name)] = l.getLatLng(); });
      return out;
    }
    function ring(E, N, a, b, tDeg, scale) {  // a, b in m; t azimuth of the major axis from north (clockwise)
      const t = tDeg * Math.PI / 180, ue = Math.sin(t), un = Math.cos(t), ve = Math.cos(t), vn = -Math.sin(t), pts = [];
      for (let k = 0; k < 72; k++) {
        const th = 2 * Math.PI * k / 72, x = a * scale * Math.cos(th), y = b * scale * Math.sin(th);
        pts.push([N + x * un + y * vn, E + x * ue + y * ve]);
      }
      return pts;
    }
    function drawEllipses() {
      if (ellLayer) { map.removeLayer(ellLayer); ellLayer = null; }
      const data = window.ctrlnetMeasured;
      const info = {points: 0, relative: 0, scale: null, level: document.getElementById("mell-level").value, failed: 0};
      window.ctrlnetEllipses = info;
      if (!data || !document.getElementById("mell-show").checked) return;
      const sets = ellipseSets(data), ll = pointLatLngs(), conf = info.level === "conf";
      const pct = sets.length ? pctOf(sets[0][1]) : "95";
      info.confidence = sets.length ? sets[0][1].confidence : null;
      document.getElementById("mell-level-conf").textContent = pct + "%";
      const names = Object.keys(ll);
      if (!sets.length || !names.length) return;
      let scale = document.getElementById("mell-scale").value;
      if (scale === "auto") {
        const lat = names.map(n => ll[n].lat), lng = names.map(n => ll[n].lng);
        const extent = Math.max(Math.max(...lat) - Math.min(...lat), Math.max(...lng) - Math.min(...lng), 1);
        const amax = Math.max(0, ...sets.flatMap(([, e]) => (e.points || []).map(p => p.a_conf_mm))) / 1000;
        scale = amax > 0 ? Math.pow(10, Math.floor(Math.log10(0.1 * extent / amax))) : 1;
      }
      scale = Number(scale); info.scale = scale;
      ellLayer = L.layerGroup().addTo(map);
      window.ctrlnetEllipseLayer = ellLayer;
      const lvl = (data.mode === "design" ? "先验 " : "") + (conf ? pct + "%" : "标准");
      sets.forEach(([net, e]) => {
        (e.points || []).forEach(p => {
          const c = ll[p.name]; if (!c) return;
          const a = (conf ? p.a_conf_mm : p.a_mm), b = (conf ? p.b_conf_mm : p.b_mm);
          L.polygon(ring(c.lng, c.lat, a / 1000, b / 1000, p.t_deg, scale), {pane: "ellipsePane", color: "#f472b6", weight: 1.6,
            fillColor: "#f9a8d4", fillOpacity: 0.12, className: "mell-point"})
            .bindTooltip(p.name + " · " + lvl + " 椭圆 a " + fmt(a, 1) + " / b " + fmt(b, 1) + " mm，t " + fmt(p.t_deg, 1) + "°" +
              (p.sigma_U_mm !== undefined ? "；σU " + fmt(conf ? p.U_conf_mm : p.sigma_U_mm, 1) + " mm" : "") + "（×" + scale + "）")
            .addTo(ellLayer);
          info.points++;
        });
        if (!document.getElementById("mell-rel").checked) return;
        (e.relative || []).forEach(r => {
          const c1 = ll[r.from], c2 = ll[r.to]; if (!c1 || !c2) return;
          const a = (conf ? r.a_conf_mm : r.a_mm), b = (conf ? r.b_conf_mm : r.b_mm);
          const color = r.passed === undefined ? "#38bdf8" : (r.passed ? "#22c55e" : "#ef4444");
          if (r.passed === false) info.failed++;
          L.polygon(ring((c1.lng + c2.lng) / 2, (c1.lat + c2.lat) / 2, a / 1000, b / 1000, r.t_deg, scale),
            {pane: "ellipsePane", color: color, weight: 1.3, dashArray: "4 3", fillOpacity: 0.05,
              className: "mell-rel" + (r.passed === false ? " mell-fail" : "")})
            .bindTooltip(r.from + "–" + r.to + " · 相对 " + lvl + " a " + fmt(a, 1) + " mm，D " + fmt(r.distance_m, 1) + " m" +
              (r.allowable_mm !== undefined ? "；限差 " + fmt(r.allowable_mm, 1) + " mm（" + pct + "%）" + (r.passed ? "通过" : "超限") : ""))
            .addTo(ellLayer);
          info.relative++;
        });
      });
      document.getElementById("mell-note").textContent = "放大 " + scale + "×；点位 " + info.points + "、相对 " + info.relative +
        "（" + lvl + "，相对椭圆画在边中点）";
    }
    function showTolerance(data) {
      const box = document.getElementById("measured-tolerance-result");
      box.textContent = ""; box.hidden = true;
      const sets = ellipseSets(data).filter(([, e]) => e.tolerance);
      if (!sets.length) return;
      sets.forEach(([net, e]) => {
        const t = e.tolerance, failed = t.failed || [], n = (e.relative || []).length;
        const p = document.createElement("div");
        p.className = failed.length ? "fail" : "pass"; p.dataset.network = net;
        p.textContent = (sets.length > 1 ? net + "：" : "") + (data.mode === "design" ? "先验 " : "") + "相对限差 " + t.c_mm + " mm + " + t.ppm + " ppm（" +
          pctOf(e) + "% 长半轴），检核 " + n + " 条：" + (failed.length ? "超限 " + failed.length + " 条" : "全部通过");
        box.append(p);
        if (failed.length) {
          const ul = document.createElement("ul");
          (e.relative || []).filter(r => r.passed === false).forEach(r => {
            const li = document.createElement("li");
            li.textContent = r.from + "–" + r.to + "：" + fmt(r.a_conf_mm, 1) + " mm > " + fmt(r.allowable_mm, 1) + " mm（D " + fmt(r.distance_m, 0) + " m）";
            ul.append(li);
          });
          box.append(ul);
        }
      });
      box.hidden = false;
    }
    window.ctrlnetPointLatLngs = pointLatLngs;
    window.ctrlnetFitEllipses = () => {  // view the whole network with its ellipses (used for screenshots)
      map.closePopup();
      if (ellLayer && ellLayer.getLayers().length) map.fitBounds(L.featureGroup(ellLayer.getLayers()).getBounds().pad(0.15));
    };
    window.ctrlnetClearEllipses = () => { if (ellLayer) { map.removeLayer(ellLayer); ellLayer = null; } };
    ["mell-show", "mell-level", "mell-rel", "mell-scale"].forEach(id => document.getElementById(id).addEventListener("change", drawEllipses));
    function row(dl, key, value, cls) {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = key; dd.textContent = value; if (cls) dd.className = cls;
      dl.append(dt, dd);
    }
    function setSource(source) {  // the panel shows either a measured adjustment or the a-priori (design) ellipses
      box.dataset.source = source;
      ["measured-md", "measured-csv", "measured-obs-csv"].forEach(id => { document.getElementById(id).hidden = source === "design"; });
      document.getElementById("measured-table-wrap").hidden = source === "design";
    }
    function designQuery(extra) {
      const tol = document.getElementById("measured-tolerance").value.trim();
      return "/api/design/ellipses?scenario=" + encodeURIComponent(state.selectedScenario) +
        "&model=" + encodeURIComponent(document.getElementById("measured-model").value) +
        "&zeta=" + encodeURIComponent(document.getElementById("measured-zeta").value) +
        (function(){ const d=document.getElementById("measured-leveling-datum");
          const q=document.getElementById("measured-quasi-stable");
          let s=""; if (d && d.value && d.value!=="auto") s+="&leveling_datum="+encodeURIComponent(d.value);
          if (q && q.value.trim()) s+="&quasi_stable="+encodeURIComponent(q.value.trim()); return s; })() +
        (tol ? "&tolerance=" + encodeURIComponent(tol) : "") + confQuery() + (extra || "");
    }
    const designRun = document.getElementById("design-ellipse-run");
    designRun.addEventListener("click", async () => {
      designRun.disabled = true; box.hidden = true; status.className = ""; status.textContent = "正在计算设计（先验）误差椭圆…";
      window.ctrlnetClearEllipses();
      try {
        const response = await fetch(designQuery(), {headers: {Accept: "application/json"}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
        const sets = ellipseSets(data);
        if (!sets.length) throw new Error("当前方案没有可计算先验椭圆的平差点（平面 / GNSS / 联合设计）");
        const dl = document.getElementById("measured-summary"); dl.textContent = "";
        document.getElementById("measured-obs").textContent = "";
        const labels = {planar: "平面网", gnss3d: "GNSS 三维网", hybrid: "联合设计（平面 + 水准 + GNSS 三维）"};
        sets.forEach(([net, e]) => {
          const h = document.createElement("dt"); h.className = "measured-section"; h.dataset.network = net;
          h.textContent = "先验误差椭圆 · " + (labels[net] || net);
          dl.append(h, document.createElement("dd"));
          row(dl, "置信系数", fmt(e.factor, 4) + "（" + e.method + "，σ0 = 1）" + (e.factor_3d ? "；1D " + fmt(e.factor_1d, 2) + " / 3D " + fmt(e.factor_3d, 4) : ""));
          row(dl, "椭圆", "点位 " + (e.points || []).length + "、相对 " + (e.relative || []).length + "；多余观测 " + e.dof);
          const big = (e.points || []).reduce((m, p) => (!m || p.a_conf_mm > m.a_conf_mm) ? p : m, null);
          if (big) row(dl, "最大 " + pctOf(e) + "% 长半轴", big.name + " " + fmt(big.a_conf_mm, 2) + " mm");
        });
        setSource("design");
        ["ellipse-csv", "geojson", "dxf"].forEach(f => { document.getElementById("measured-" + f).href = designQuery("&format=" + f); });
        status.textContent = "设计（先验）误差椭圆完成（" + sets.map(([n]) => labels[n] || n).join(" + ") + "；σ0 = 1，χ² 系数，无需观测值）";
        box.hidden = false;
        window.ctrlnetMeasured = data;
        document.getElementById("measured-ellipse-ctl").hidden = false;
        showTolerance(data);
        drawEllipses();
      } catch (err) {
        status.className = "error"; status.textContent = "设计椭圆失败：" + err.message;
      } finally {
        designRun.disabled = false;
      }
    });
    function finish(data, types, labels) {
      setSource("measured");
      document.getElementById("measured-md").href = query("&format=md");
      ["csv", "obs-csv", "geojson", "dxf"].forEach(f => { document.getElementById("measured-" + f).href = query("&format=" + f); });
      status.textContent = "实测平差完成（" + (types.map(t => labels[t] || t).join(" + ")) + "；" + (data.snooping.test === "w" ? "Baarda w" : "Pope τ") + "，临界值 " + fmt(data.snooping.critical_value, 2) + "）" +
        (data.sigma0_hat < 1e-6 && data.dof > 0 ? "\n注意：残差≈0，观测值与工程坐标完全一致，可能是设计值而非外业实测值。" : "");
      document.getElementById("measured-ellipse-csv").href = query("&format=ellipse-csv");
      box.hidden = false;
      window.ctrlnetMeasured = data;
      document.getElementById("measured-ellipse-ctl").hidden = !ellipseSets(data).length;
      showTolerance(data);
      drawEllipses();
    }
    function renderHybrid(data, dl, body, labels) {
      const h = document.createElement("dt"); h.className = "measured-section"; h.textContent = labels.hybrid; h.dataset.network = "hybrid";
      dl.append(h, document.createElement("dd"));
      const g0 = data.global_test_initial, g = data.global_test, sn = data.snooping;
      row(dl, "观测 / 参与", data.n_observations + " / " + data.n_active + "（" + data.n_rows + " 行），多余观测 " + data.dof);
      row(dl, "验后 σ̂0", fmt(data.sigma0_hat, 3) + "（先验 1）" + (data.converged ? "" : "，未收敛"));
      row(dl, "整体检验 α", String(g.alpha));
      row(dl, "χ² 剔除前", fmt(g0.statistic, 2) + " / 临界 " + fmt(g0.critical_value, 2) + " · " + (g0.passed ? "通过" : "拒绝"), g0.passed ? "pass" : "fail");
      row(dl, "χ² 最终", fmt(g.statistic, 2) + " / 临界 " + fmt(g.critical_value, 2) + " · " + (g.passed ? "通过" : "拒绝"), g.passed ? "pass" : "fail");
      row(dl, "剔除粗差", sn.removed.length ? sn.removed.join(", ") : "无", sn.removed.length ? "fail" : "pass");
      if (sn.stopped_by_limit) row(dl, "探测停止", "仍有疑似粗差；探测因剔除上限或可解性保护停止，请检查标记观测。", "fail");
      if (data.robust) row(dl, "稳健 " + data.robust.method, "淘汰 " + ((data.robust.rejected || []).join(", ") || "无") + "；降权 " + ((data.robust.downweighted || []).join(", ") || "无") + "（明细见下方）");
      if (data.vce) row(dl, "方差分量 " + (data.vce.method === "helmert" ? "Helmert" : "Förstner"),
        (data.vce.groups || []).map(g => g.label.split("（")[0] + " f=" + fmt(g.factor, 3)).join("；") + "（明细见下方）", data.vce.converged ? "pass" : "fail");
      (sn.history || []).filter(x => (x.tied_with || []).length).forEach(x =>
        row(dl, "无法区分", x.removed + " 与 " + x.tied_with.join(", ") + " 的 |w| 相同，剔除对象为任选", "fail"));
      row(dl, "CRS / ζ 模型", (data.crs || "—") + " / " + data.zeta_model);
      if (data.zeta_grid) row(dl, "ζ 格网", (data.zeta_grid.name || "—") + "（" + data.zeta_grid.nrows + "×" + data.zeta_grid.ncols + "）");
      (data.zeta || []).forEach(z => row(dl, z.name, fmt(z.value, 4) + " ± " + fmt(z.sigma, 4)));
      const free = (data.points || []).filter(p => p.sigma_H_mm !== undefined && !p.fixed_h);
      if (free.length) row(dl, "最大 σH", fmt(Math.max(...free.map(p => p.sigma_H_mm)), 1) + " mm");
      const freeEN = (data.points || []).filter(p => p.sigma_E_mm !== undefined);
      if (freeEN.length) row(dl, "最大 σE/σN", fmt(Math.max(...freeEN.map(p => Math.max(p.sigma_E_mm, p.sigma_N_mm))), 1) + " mm");
      if (data.reliability) {
        const rb = data.reliability;
        row(dl, "可靠性 δ0 / λ0", fmt(rb.delta0, 3) + " / " + fmt(rb.lambda0, 3) + "（α0=" + fmt(rb.alpha, 4) + "，功效 " + fmt(rb.power, 2) + (rb.convention === "baarda-1968" ? "，Baarda 1968" : rb.convention === "custom" ? "，用户设定" : rb.convention === "design-0.05" ? "，与设计默认相同" : "") + "）");
        row(dl, "min r_i / 最大 MDB / 外部", fmt(rb.min_r_i, 3) + " / " + (rb.max_mdb == null ? "—" : fmt(rb.max_mdb, 1) + (rb.max_mdb_unit === "arcsec" ? "″" : " mm")) + " / " + (rb.max_external_mm == null ? "—" : fmt(rb.max_external_mm, 1) + " mm"));
        { const js = jointSummary(rb); if (js) row(dl, "整条基线联合检验", js.text, js.cls); }
      }
      const kindLabels = {distance: "距离", angle: "角度", azimuth: "方位角", direction: "方向", leveling: "水准高差", gnss3d: "GNSS 三维基线"};
      const order = ["distance", "angle", "azimuth", "direction", "leveling", "gnss3d"];
      order.forEach(kind => {
        const obs = data.observations.filter(o => o.kind === kind);
        if (!obs.length) return;
        const tr = document.createElement("tr"); tr.className = "measured-group";
        const td = document.createElement("td"); td.colSpan = 7; td.textContent = kindLabels[kind]; tr.append(td); body.append(tr);
        obs.forEach(o => {
          const r = document.createElement("tr"); r.className = o.status; r.dataset.kind = kind;
          { const tip = jointTip(o); if (tip) r.title = tip; }
          const stat = o.statistic !== undefined ? o.statistic : o.statistic_at_removal;
          const big = Array.isArray(stat) ? stat.reduce((m, v) => Math.abs(v) > Math.abs(m) ? v : m, 0) : stat;
          const res = kind === "gnss3d"
            ? (o.residual_mm ? o.residual_mm.map(v => fmt(v, 1)).join(" / ") + " mm" : "—")
            : (o.residual === undefined ? "—" : fmt(o.residual, 2) + " " + (o.residual_unit === "arcsec" ? "″" : "mm"));
          const mdbU = o.mdb_unit === "arcsec" ? "″" : (o.mdb_unit ? " " + o.mdb_unit : " mm");
          const mdbT = o.mdb === undefined || o.mdb === null ? "—" : fmt(o.mdb, 1) + mdbU;
          const extT = (o.external_max_norm_mm == null && o.external_max_mm == null) ? "—" : fmt(o.external_max_norm_mm != null ? o.external_max_norm_mm : o.external_max_mm, 1);
          const rT = o.r_i !== undefined && o.r_i !== null ? fmt(o.r_i, 3) : (o.redundancy !== undefined && o.redundancy !== null ? (Array.isArray(o.redundancy) ? fmt(Math.min(...o.redundancy.filter(v => v != null)), 3) : fmt(o.redundancy, 3)) : "—");
          [o.id + " " + o.ends.join("→"), res, fmt(big, 2), rT, mdbT, extT, {ok: "正常", removed: "已剔除", flagged: "超限"}[o.status] || o.status].forEach(text => {
            const c = document.createElement("td"); c.textContent = text; r.append(c);
          });
          body.append(r);
        });
      });
    }
    run.addEventListener("click", async () => {
      run.disabled = true; box.hidden = true; status.className = ""; status.textContent = "正在平差…";
      window.ctrlnetClearEllipses();
      try {
        const response = await fetch(query(), {headers: {Accept: "application/json"}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
        const dl = document.getElementById("measured-summary"); dl.textContent = "";
        const body = document.getElementById("measured-obs"); body.textContent = "";
        const types = data.network_types || ["planar"];
        const labels = {planar: "平面网", leveling: "水准网（高程）", gnss3d: "GNSS 三维网", hybrid: "联合平差（平面 + 水准 + GNSS 三维）"};
        if (data.network_type === "hybrid") {
          renderHybrid(data, dl, body, labels);
          renderRobust([["hybrid", data]], labels);
          renderVce(data);
          renderRepeats(data.repeats);
          finish(data, ["hybrid"], labels);
          return;
        }
        const sections = (types.includes("planar") ? [["planar", data]] : [])
          .concat((data.components || []).map(c => [c.network_type, c]));
        const multi = sections.length > 1 || (data.components || []).length > 0;
        const vec = (a, d) => Array.isArray(a) ? a.map(v => fmt(v, d)).join(" / ") : fmt(a, d);
        const maxAbs = a => Array.isArray(a) ? a.reduce((m, v) => (v === null || v === undefined) ? m : (Math.abs(v) > Math.abs(m) ? v : m), 0) : a;
        sections.forEach(([type, d]) => {
          if (multi) { const h = document.createElement("dt"); h.className = "measured-section"; h.textContent = labels[type] || type; h.dataset.network = type; dl.append(h, document.createElement("dd")); }
          const g0 = d.global_test_initial, g = d.global_test, sn = d.snooping || {removed: []};
          row(dl, "观测 / 参与", d.n_observations + " / " + d.n_active + "，多余观测 " + d.dof);
          row(dl, "验后 σ̂0", fmt(d.sigma0_hat, 3) + "（先验 1）" + (d.converged === false ? "，未收敛" : ""));
          if (g) row(dl, "整体检验 α", String(g.alpha));
          if (g0) row(dl, "χ² 剔除前", fmt(g0.statistic, 2) + " / 临界 " + fmt(g0.critical_value, 2) + " · " + (g0.passed ? "通过" : "拒绝"), g0.passed ? "pass" : "fail");
          if (g) row(dl, "χ² 最终", fmt(g.statistic, 2) + " / 临界 " + fmt(g.critical_value, 2) + " · " + (g.passed ? "通过" : "拒绝"), g.passed ? "pass" : "fail");
          row(dl, "剔除粗差", sn.removed.length ? sn.removed.join(", ") : "无", sn.removed.length ? "fail" : "pass");
          if (sn.stopped_by_limit) row(dl, "探测停止", "仍有疑似粗差；探测因剔除上限或可解性保护停止，请检查标记观测。", "fail");
          if (d.robust) row(dl, "稳健 " + d.robust.method, "淘汰 " + ((d.robust.rejected || d.robust.outliers || []).join(", ") || "无") + "；降权 " + ((d.robust.downweighted || d.robust.suspected || []).join(", ") || "无") + "（明细见下方）");
          if (type === "leveling") {
            const free = (d.points || []).filter(pt => !pt.fixed);
            row(dl, "最大 σH", fmt(Math.max(...free.map(pt => pt.sigma_H_mm || 0)), 1) + " mm（" + free.length + " 个待定点）");
          }
          if (type === "gnss3d") {
            const free = (d.points || []).filter(pt => !pt.fixed);
            row(dl, "最大 σ3D", fmt(Math.max(...free.map(pt => Math.hypot(...(pt.sigma_XYZ_mm || [0])))), 1) + " mm（" + free.length + " 个待定点）");
          }
          if (d.reliability) {
            const rb = d.reliability;
            row(dl, "可靠性 δ0 / λ0", fmt(rb.delta0, 3) + " / " + fmt(rb.lambda0, 3) + "（α0=" + fmt(rb.alpha, 4) + "，功效 " + fmt(rb.power, 2) + (rb.convention === "baarda-1968" ? "，Baarda 1968" : rb.convention === "custom" ? "，用户设定" : rb.convention === "design-0.05" ? "，与设计默认相同" : "") + "）");
            row(dl, "min r_i / 最大 MDB / 外部", fmt(rb.min_r_i, 3) + " / " + (rb.max_mdb == null ? "—" : fmt(rb.max_mdb, 1) + (rb.max_mdb_unit === "arcsec" ? "″" : " mm")) + " / " + (rb.max_external_mm == null ? "—" : fmt(rb.max_external_mm, 1) + " mm"));
            { const js = jointSummary(rb); if (js) row(dl, "整条基线联合检验", js.text, js.cls); }
          }
          if (multi) {
            const tr = document.createElement("tr"); tr.className = "measured-group";
            const td = document.createElement("td"); td.colSpan = 7; td.textContent = labels[type] || type; tr.append(td); body.append(tr);
          }
          const obs = type === "planar" ? data.observations.filter(o => o.kind !== "leveling" && o.kind !== "gnss3d") : d.observations;
          obs.forEach(o => {
            const tr = document.createElement("tr"); tr.className = o.status; tr.dataset.kind = o.kind;
            const stat = o.statistic !== undefined ? o.statistic : o.statistic_at_removal;
            { const tip = jointTip(o); if (tip) tr.title = tip; }
            let res;
            if (type === "planar") res = o.residual === undefined ? "—" : fmt(o.residual, 2) + " " + o.unit;
            else res = o.residual_mm === undefined ? "—" : vec(o.residual_mm, 1) + " mm";
            const label = type === "planar" ? o.id : o.id + " " + o.from + "→" + o.to;
            const mdbU = o.mdb_unit === "arcsec" ? "″" : (o.mdb_unit ? " " + o.mdb_unit : " mm");
            const mdbT = o.mdb === undefined || o.mdb === null ? "—" : fmt(o.mdb, 1) + mdbU;
            const extT = (o.external_max_norm_mm == null && o.external_max_mm == null) ? "—" : fmt(o.external_max_norm_mm != null ? o.external_max_norm_mm : o.external_max_mm, 1);
            const rT = o.r_i !== undefined && o.r_i !== null ? fmt(o.r_i, 3) : (o.redundancy !== undefined && o.redundancy !== null ? (Array.isArray(o.redundancy) ? fmt(Math.min(...o.redundancy.filter(v => v != null)), 3) : fmt(o.redundancy, 3)) : "—");
            [label, res, fmt(maxAbs(stat), 2), rT, mdbT, extT, {ok: "正常", removed: "已剔除", flagged: "超限"}[o.status] || o.status].forEach(text => {
              const td = document.createElement("td"); td.textContent = text; tr.append(td);
            });
            body.append(tr);
          });
        });
        renderRobust(sections, labels);
        renderVce(null);
        renderRepeats(data.repeats);
        finish(data, types, labels);
      } catch (err) {
        status.className = "error"; status.textContent = "实测平差失败：" + err.message;
      } finally { run.disabled = false; }
    });
    const importBtn = document.getElementById("measured-import-run");
    const reduceBox = document.getElementById("measured-reduce");
    const reduceOpts = document.getElementById("measured-reduce-opts");
    if (reduceBox && reduceOpts) {
      reduceBox.addEventListener("change", () => { reduceOpts.hidden = !reduceBox.checked; });
      reduceOpts.hidden = !reduceBox.checked;  // a tick before binding (page still booting) is honoured too
    }
    window.ctrlnetImportBound = true;
    function reduceOptions() {
      if (!reduceBox || !reduceBox.checked) return null;
      const n = document.getElementById("measured-reduce-n").value;
      return {surface: document.getElementById("measured-reduce-surface").value,
        refraction_k: Number(document.getElementById("measured-reduce-k").value || 0.13),
        geoid_n_m: n === "" ? null : Number(n)};
    }
    function reductionText(r) {
      if (!r) return "";
      const c = r.counts || {};
      const fmt = (v, d) => (v === null || v === undefined) ? "—" : Number(v).toFixed(d);
      return " 归算至 " + r.crs + "（" + (r.options.surface === "sealevel" ? "大地水准面" : "椭球面") + "）：距离 " + (c.distance || 0) +
        "、方向 " + (c.direction || 0) + "、角度 " + (c.angle || 0) + " 条；线尺度比 " + fmt(r.line_scale_min, 8) + "–" + fmt(r.line_scale_max, 8) +
        "，距离最大改正 " + fmt(r.max_distance_change_mm, 1) + " mm，t−T 最大 " + fmt(r.max_angular_correction_arcsec, 2) + "″。";
    }
    importBtn.addEventListener("click", async () => {
      const file = document.getElementById("measured-file").files[0];
      status.className = "";
      if (!file) { status.className = "error"; status.textContent = "请先选择观测文件"; return; }
      if (file.size > 5000000) { status.className = "error"; status.textContent = "观测文件过大（上限 5 MB）"; return; }
      importBtn.disabled = true; status.textContent = "正在导入 " + file.name + "…";
      try {
        const text = await file.text();
        if (document.getElementById("measured-format").value === "session-covariance") {
          const r2 = await fetch("/api/observations/session-covariance", {
            method: "POST", headers: {"Content-Type": "application/json", Accept: "application/json"},
            body: JSON.stringify({scenario: state.selectedScenario, text: text, format: /\.csv$/i.test(file.name) ? "csv" : "auto"}),
          });
          const d2 = await r2.json();
          if (!r2.ok) throw new Error(d2.detail || ("HTTP " + r2.status));
          status.textContent = "已导入 " + d2.n_sessions + " 个时段的协方差（" + d2.n_cross_blocks + " 个跨基线块，版本 " + d2.version + "）。" + d2.note + " 点击“运行实测平差”。";
          window.ctrlnetMeasuredImport = d2;
          return;
        }
        const response = await fetch("/api/observations/import", {
          method: "POST", headers: {"Content-Type": "application/json", Accept: "application/json"},
          body: JSON.stringify({scenario: state.selectedScenario, text: text, filename: file.name,
            format: document.getElementById("measured-format").value, mode: document.getElementById("measured-mode").value,
            reduce: reduceOptions()}),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
        box.hidden = true;
        status.textContent = "已导入 " + data.imported + " 条（" + data.format + "，" + (data.mode === "replace" ? "替换" : "合并") +
          "）：更新 " + data.updated + "，新增 " + data.added + "；方案现有 " + data.observations + " 条观测（版本 " + data.version + "）。点击“运行实测平差”（地图图层请刷新页面）。" +
          (data.sessions && data.sessions.note ? " " + data.sessions.note : "") +
          reductionText(data.reduction) + (data.warnings && data.warnings.length ? " ⚠ " + data.warnings.join("；") : "");
        window.ctrlnetMeasuredImport = data;
      } catch (err) {
        status.className = "error"; status.textContent = "导入失败：" + err.message;
      } finally { importBtn.disabled = false; }
    });
  }


  function setupProjectCrs() {
    const search = document.getElementById("crs-search");
    const results = document.getElementById("crs-results");
    const info = document.getElementById("crs-current-info");
    const status = document.getElementById("crs-status");
    const apply = document.getElementById("crs-apply");
    if (!search || !apply) return;
    const send = async (url, method, body) => {
      const response = await fetch(url, {method: method, headers: {"Content-Type": "application/json", Accept: "application/json"},
        body: JSON.stringify(body)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
      return data;
    };
    const post = (url, body) => send(url, "POST", body);
    const put = (url, body) => send(url, "PUT", body);
    let selected = null, timer = 0;
    const fmtInfo = (rec, prefix) => {
      if (!rec) return prefix || "—";
      const h0 = rec.h0 ? "，投影面 " + rec.h0 + " m（R=" + (rec.R ? rec.R.toFixed(3) : "—") + " m，a′=" + (rec.a_prime ? rec.a_prime.toFixed(3) : "—") + " m）" : "";
      const area = rec.area_of_use ? "；适用范围：" + rec.area_of_use : "";
      return (prefix || "") + rec.name + "（" + rec.id + "）椭球 " + rec.ellipsoid + "，中央经线 " + rec.cm + "°E，FE " + rec.fe + " / FN " + rec.fn + "，k0=" + rec.k0 + h0 + area;
    };
    const select = (rec) => {
      selected = rec;
      apply.disabled = !rec;
      status.className = "measured-hint";
      status.textContent = rec ? "已选：" + fmtInfo(rec, "") + "。点“写入工程”保存。" : "";
      Array.from(results.querySelectorAll("button")).forEach(b => b.setAttribute("aria-selected", b.dataset.id === rec.id ? "true" : "false"));
      window.ctrlnetCrs = Object.assign({}, window.ctrlnetCrs || {}, {selected: rec});
    };
    const refresh = async (crs) => {
      const cur = crs || (state.project && state.project.summary && state.project.summary.crs);
      if (!cur) { info.textContent = "当前工程没有 CRS"; return; }
      try {
        const rec = await getJSON("/api/crs/describe?crs=" + encodeURIComponent(cur));
        info.textContent = "当前：" + fmtInfo(rec, "");
        window.ctrlnetCrs = Object.assign({}, window.ctrlnetCrs || {}, {current: rec});
      } catch (err) {
        info.textContent = "当前：" + cur + "（无法读取参数：" + err.message + "）";
      }
    };
    window.ctrlnetRefreshCrs = refresh;
    const runSearch = async (q) => {
      const lon = state.project && state.project.points && state.project.points[0] && state.project.points[0].lon;
      const lat = state.project && state.project.points && state.project.points[0] && state.project.points[0].lat;
      let url = "/api/crs/catalog?q=" + encodeURIComponent(q) + "&limit=30";
      if (lon != null && lat != null) url += "&lon=" + encodeURIComponent(lon) + "&lat=" + encodeURIComponent(lat);
      const data = await getJSON(url);
      results.innerHTML = "";
      (data.crs || []).forEach(rec => {
        const li = document.createElement("li");
        const btn = document.createElement("button");
        btn.type = "button"; btn.dataset.id = rec.id;
        btn.innerHTML = "<strong></strong><span class='crs-meta'></span>";
        btn.querySelector("strong").textContent = rec.id + "  " + rec.name;
        btn.querySelector(".crs-meta").textContent = "椭球 " + rec.ellipsoid + " · CM " + rec.cm + "°E · FE " + rec.fe
          + (rec.area_of_use ? " · " + rec.area_of_use : "");
        btn.addEventListener("click", () => select(rec));
        li.append(btn); results.append(li);
      });
      window.ctrlnetCrs = Object.assign({}, window.ctrlnetCrs || {}, {lastSearch: data.crs || [], query: q});
    };
    search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => runSearch(search.value).catch(err => { status.className = "error"; status.textContent = err.message; }), 200); });
    document.getElementById("project-crs-block").addEventListener("toggle", ev => {
      if (ev.target.open && !results.children.length) runSearch(search.value).catch(() => {});
    });
    document.getElementById("crs-custom-preview").addEventListener("click", async () => {
      status.className = "measured-hint"; status.textContent = "正在生成…";
      try {
        const body = {ellipsoid: document.getElementById("crs-ell").value, cm: document.getElementById("crs-cm").value,
          fe: document.getElementById("crs-fe").value, fn: document.getElementById("crs-fn").value,
          k0: document.getElementById("crs-k0").value, h0: document.getElementById("crs-h0").value,
          lat0: document.getElementById("crs-lat0").value || null, name: document.getElementById("crs-name").value};
        const data = await post("/api/crs/define", body);
        select(data.info);
        status.textContent = "已生成 " + data.crs + "。" + fmtInfo(data.info, "");
        window.ctrlnetCrs = Object.assign({}, window.ctrlnetCrs || {}, {defined: data});
      } catch (err) { status.className = "error"; status.textContent = "生成失败：" + err.message; }
    });
    apply.addEventListener("click", async () => {
      if (!selected) return;
      apply.disabled = true; status.className = "measured-hint"; status.textContent = "正在写入…";
      try {
        const data = await put("/api/project/crs", {crs: selected.id, reproject: document.getElementById("crs-reproject").checked});
        window.ctrlnetCrs = Object.assign({}, window.ctrlnetCrs || {}, {lastSet: data});
        if (state.selectedScenario) await switchScenario(state.selectedScenario, {keepView: true});
        await refresh(data.crs);
        status.textContent = "已写入 " + data.crs + (data.reproject ? "，已重算 " + data.reprojected + " 个点" : "（未重算坐标）")
          + (data.warnings && data.warnings.length ? "。⚠ " + data.warnings.join("；") : "");
      } catch (err) { status.className = "error"; status.textContent = "写入失败：" + err.message; }
      finally { apply.disabled = !selected; }
    });
    refresh();
  }

  function setupHelmert() {
    const run = document.getElementById("helmert-run");
    if (!run) return;
    const apply = document.getElementById("helmert-apply");
    const status = document.getElementById("helmert-status");
    const text = document.getElementById("helmert-text");
    const file = document.getElementById("helmert-file");
    const fmt = (v, d) => (v === null || v === undefined) ? "—" : Number(v).toFixed(d);
    let last = null;
    file.addEventListener("change", async () => { if (file.files[0]) text.value = await file.files[0].text(); });
    const post = async (url, body) => {
      const response = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json", Accept: "application/json"},
        body: JSON.stringify(body)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
      return data;
    };
    run.addEventListener("click", async () => {
      status.className = ""; status.textContent = "估计中…"; run.disabled = true;
      try {
        const data = await post("/api/helmert/estimate", {text: text.value, model: document.getElementById("helmert-model").value,
          convention: document.getElementById("helmert-convention").value, exact: document.getElementById("helmert-exact").checked,
          pivot: document.getElementById("helmert-pivot").checked ? "centroid" : null,
          symmetric: document.getElementById("helmert-symmetric").checked, snoop: document.getElementById("helmert-snoop").checked,
          dst_sigma_mm: document.getElementById("helmert-sigma-t").value || null,
          src_sigma_mm: document.getElementById("helmert-sigma-s").value || null,
          alpha: Number(document.getElementById("helmert-alpha").value) || 0.001});
        last = data;
        const p = data.parameters, sig = data.sigma || {};
        const digits = {m: 4, arcsec: 5, ppm: 5};
        const body = document.getElementById("helmert-params"); body.textContent = "";
        ["tx", "ty", "tz", "rx", "ry", "rz", "ds"].forEach(k => {
          const tr = document.createElement("tr"); const u = p.units[k];
          [k + " (" + (u === "arcsec" ? "″" : u) + ")", fmt(p[k], digits[u]), k in sig ? fmt(sig[k], digits[u]) : "—"].forEach(t => {
            const td = document.createElement("td"); td.textContent = t; tr.append(td); });
          body.append(tr);
        });
        const rb = document.getElementById("helmert-resid"); rb.textContent = "";
        data.residuals.forEach(r => {
          const tr = document.createElement("tr");
          [r.name, fmt(r.ve_mm, 1) + " / " + fmt(r.vn_mm, 1) + " / " + fmt(r.vu_mm, 1), fmt(r.v3d_mm, 1),
           fmt(r.test_max, 2) + (r.flagged ? " ⚠" : "")].forEach(t => {
            const td = document.createElement("td"); td.textContent = t; tr.append(td); });
          if (r.flagged) tr.className = "flagged";
          rb.append(tr);
        });
        const tname = data.test === "w" ? "w" : "τ";
        document.getElementById("helmert-test-head").textContent = "max|" + tname + "|";
        const removedNode = document.getElementById("helmert-removed");
        const removed = data.removed || [];
        removedNode.hidden = !(removed.length || data.snooping);
        removedNode.textContent = removed.length
          ? "已剔除 " + removed.length + " 个公共点：" + removed.map(r => r.name + "（" + r.component + " 分量 " + tname + " = " +
              fmt(r.statistic, 2) + "，最终参数下偏差 " + fmt(r.misfit_final_3d_mm, 1) + " mm）").join("；")
          : "粗差探测：未发现超过临界值 " + fmt(data.test_critical, 2) + " 的公共点。";
        document.getElementById("helmert-md").href = URL.createObjectURL(new Blob([data.markdown], {type: "text/markdown"}));
        document.getElementById("helmert-json").href = URL.createObjectURL(new Blob([JSON.stringify({helmert: p}, null, 2)], {type: "application/json"}));
        document.getElementById("helmert-result").hidden = false;
        status.textContent = p.method + (data.symmetric ? "（对称平差）" : "") + "：公共点 " + data.n_points +
          (data.removed && data.removed.length ? "（剔除 " + data.removed.length + "）" : "") + "，多余观测 " + data.dof +
          (data.sigma0_mm === null || data.sigma0_mm === undefined ? "，σ̂0 = " + fmt(data.variance_factor, 3) + "（验前 1）" : "，σ0 = " + fmt(data.sigma0_mm, 2) + " mm") +
          "，三维残差 RMS " + fmt(data.rms_3d_mm, 2) + " mm、最大 " + fmt(data.max_3d_mm, 2) + " mm" +
          (data.global_test ? "；全局 χ² 检验" + (data.global_test.passed ? "通过" : "不通过") : "") + "。" +
          ((data.notes || []).length ? " ⚠ " + data.notes.join("；") : "");
        apply.disabled = false;
        window.ctrlnetHelmert = data;
      } catch (err) {
        status.className = "error"; status.textContent = "估计失败：" + err.message;
      } finally { run.disabled = false; }
    });
    const helmertTarget = () => (document.getElementById("helmert-target-crs").value.trim() || null);
    apply.addEventListener("click", async () => {
      if (!last) return;
      apply.disabled = true;
      try {
        const data = await post("/api/helmert/preview", {helmert: last.parameters, exact: last.exact_rotation, target_crs: helmertTarget()});
        const body = document.getElementById("helmert-preview-rows"); body.textContent = "";
        data.rows.forEach(r => {
          const tr = document.createElement("tr");
          [r.name, fmt(r.shift_m, 3), fmt(r.dE_m * 1000, 1) + " / " + fmt(r.dN_m * 1000, 1), fmt(r.dh_m * 1000, 1)].forEach(t => {
            const td = document.createElement("td"); td.textContent = t; tr.append(td); });
          body.append(tr);
        });
        document.getElementById("helmert-preview").hidden = false;
        status.textContent += " 预览：" + data.rows.length + " 点，最大水平位移（地面）" + fmt(data.max_horizontal_shift_m, 3) + " m（未写入工程）。" +
          (data.warnings.length ? " ⚠ " + data.warnings.join("；") : "");
        window.ctrlnetHelmertPreview = data;
      } catch (err) {
        status.className = "error"; status.textContent = "预览失败：" + err.message;
      } finally { apply.disabled = false; }
    });
    // built-in EPSG library: list, show provenance, preview on the project (nothing written)
    const libSel = document.getElementById("helmert-library");
    const libBtn = document.getElementById("helmert-library-apply");
    const libInfo = document.getElementById("helmert-library-info");
    const libRev = document.getElementById("helmert-library-reverse");
    let library = [];
    const showPreview = (data, label) => {
      label += data.record && data.record.target_crs && data.record.target_crs !== data.record.source_crs
        ? "（" + data.record.source_crs + " → " + data.record.target_crs + "）" : "";
      const body = document.getElementById("helmert-preview-rows"); body.textContent = "";
      data.rows.forEach(r => {
        const tr = document.createElement("tr");
        [r.name, fmt(r.shift_m, 3), fmt(r.dE_m * 1000, 1) + " / " + fmt(r.dN_m * 1000, 1), fmt(r.dh_m * 1000, 1)].forEach(t => {
          const td = document.createElement("td"); td.textContent = t; tr.append(td); });
        body.append(tr);
      });
      document.getElementById("helmert-preview").hidden = false;
      status.className = "";
      status.textContent = label + " 预览：" + data.rows.length + " 点，最大水平位移（地面）" + fmt(data.max_horizontal_shift_m, 3) + " m（未写入工程）。" +
        (data.warnings.length ? " ⚠ " + data.warnings.join("；") : "");
      window.ctrlnetHelmertPreview = data;
    };
    if (libSel) {
      fetch("/api/helmert/library", {headers: {Accept: "application/json"}}).then(r => r.json()).then(data => {
        library = data.transformations || [];
        library.forEach(e => {
          const o = document.createElement("option"); o.value = String(e.code);
          o.textContent = e.epsg + " " + e.name; libSel.append(o);
        });
        libSel.dataset.provenance = data.provenance ? data.provenance.source + "，经 " + data.provenance.via : "";
        window.ctrlnetHelmertLibrary = library.length;
      }).catch(() => { libInfo.textContent = "参数库加载失败"; });
      libSel.addEventListener("change", () => {
        const e = library.find(x => String(x.code) === libSel.value);
        libBtn.disabled = !e;
        document.getElementById("helmert-library-epoch-label").hidden = !(e && e.time_dependent);
        libInfo.textContent = e ? e.method + "；" + e.source_crs + " → " + e.target_crs + "；精度 " + (e.accuracy_m ?? "—") +
          " m；适用区域：" + e.area_of_use + (e.area_check === "polygon" ? "（按 EPSG 区域多边形 " + e.extent_code + " 判断）" : "（按范围框判断）") +
          (e.time_dependent ? "；时间相关（参考历元 " + e.epoch + "，需填坐标历元）" : "") +
          "；来源：" + libSel.dataset.provenance : "";
      });
      libBtn.addEventListener("click", async () => {
        libBtn.disabled = true;
        try {
          const body = {epsg: libSel.value, reverse: libRev.checked, target_crs: helmertTarget()};
          const ep = document.getElementById("helmert-library-epoch").value;
          if (ep !== "") body.epoch = ep;
          const data = await post("/api/helmert/preview", body);
          showPreview(data, "EPSG:" + libSel.value + (libRev.checked ? "（反向）" : ""));
        } catch (err) {
          status.className = "error"; status.textContent = "预览失败：" + err.message;
        } finally { libBtn.disabled = false; }
      });
    }
    window.ctrlnetHelmertBound = true;
  }

  // pre-adjustment closure checks (levelling loops / routes / forward-back, GNSS independent loops / repeats)
  function setupClosures() {
    const run = document.getElementById("closure-run"), status = document.getElementById("closure-status");
    const out = document.getElementById("closure-result"), md = document.getElementById("closure-md");
    const query = (fmt) => {
      let q = "/api/closures?scenario=" + encodeURIComponent(state.selectedScenario) +
        "&grade=" + encodeURIComponent(document.getElementById("closure-grade").value) +
        "&terrain=" + encodeURIComponent(document.getElementById("closure-terrain").value) +
        "&leveling_standard=" + encodeURIComponent((document.getElementById("closure-leveling-standard") || {value: "gb12898"}).value) +
        "&gnss_rule=" + encodeURIComponent(document.getElementById("closure-gnss-rule").value) +
        "&gnss_a=" + encodeURIComponent(document.getElementById("closure-gnss-a").value || "10") +
        "&gnss_b=" + encodeURIComponent(document.getElementById("closure-gnss-b").value || "5") +
        "&edition=" + encodeURIComponent(document.getElementById("closure-edition").value || "2024");
      const ggrade = document.getElementById("closure-gnss-grade").value;
      if (ggrade) q += "&gnss_grade=" + encodeURIComponent(ggrade);
      const ringEl = document.getElementById("closure-ring-sides"), trvEl = document.getElementById("closure-traverse");
      if (ringEl && ringEl.value && ringEl.value !== "off") q += "&ring_sides=" + encodeURIComponent(ringEl.value);
      if (trvEl && trvEl.checked) q += "&traverse_check=true";
      const edmEl = document.getElementById("closure-edm");
      if (edmEl && edmEl.checked) q += "&edm_check=true";
      const apEl = document.getElementById("closure-auto-pair");
      if (apEl && apEl.checked) q += "&auto_pair=true";
      const maxn = (document.getElementById("closure-max-n").value || "").trim();
      if (maxn) q += "&max_async_n=" + encodeURIComponent(maxn);
      [["closure-min-indep","min_indep_per_point"],["closure-min-ratio","min_indep_ratio"],
       ["closure-min-sessions","min_sessions"],["closure-min-hours","min_session_hours"]].forEach(([id, k]) => {
        const v = (document.getElementById(id).value || "").trim();
        if (v) q += "&" + k + "=" + encodeURIComponent(v);
      });
      return q + (fmt ? "&format=" + fmt : "");
    };
    const tdefs = document.getElementById("traverse-defs"), tsave = document.getElementById("traverse-save");
    const tstat = document.getElementById("traverse-save-status");
    if (tdefs && tsave) {
      fetch("/api/traverses").then(r => r.json()).then(d => { if (d.traverses && d.traverses.length) tdefs.value = JSON.stringify(d.traverses, null, 2); }).catch(() => {});
      tsave.addEventListener("click", async () => {
        tstat.textContent = "";
        let parsed;
        try { parsed = tdefs.value.trim() ? JSON.parse(tdefs.value) : []; } catch (err) { tstat.textContent = "JSON 格式有误：" + err.message; return; }
        try {
          const resp = await fetch("/api/traverses", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({traverses: parsed})});
          const d = await resp.json();
          if (!resp.ok) throw new Error(d.detail || ("HTTP " + resp.status));
          tstat.textContent = "已保存 " + d.traverses.length + " 条导线定义。";
        } catch (err) { tstat.textContent = "保存失败：" + err.message; }
      });
    }
    const edefs = document.getElementById("edm-defs"), esave = document.getElementById("edm-save");
    const estat = document.getElementById("edm-save-status");
    if (edefs && esave) {
      fetch("/api/edm-checks").then(r => r.json()).then(d => { if (d.edm_checks && Object.keys(d.edm_checks).length) edefs.value = JSON.stringify(d.edm_checks, null, 2); }).catch(() => {});
      esave.addEventListener("click", async () => {
        estat.textContent = "";
        let parsed;
        try { parsed = edefs.value.trim() ? JSON.parse(edefs.value) : {}; } catch (err) { estat.textContent = "JSON 格式有误：" + err.message; return; }
        try {
          const resp = await fetch("/api/edm-checks", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({edm_checks: parsed})});
          const d = await resp.json();
          if (!resp.ok) throw new Error(d.detail || ("HTTP " + resp.status));
          const n = (d.edm_checks.ranging || []).length, t = d.edm_checks.trig_height ? (d.edm_checks.trig_height.sides || []).length : 0;
          estat.textContent = "已保存：测距 " + n + " 条边，三角高程 " + t + " 条边。";
        } catch (err) { estat.textContent = "保存失败：" + err.message; }
      });
    }
    const cell = (tr, text, cls) => { const td = document.createElement("td"); td.textContent = text; if (cls) td.className = cls; tr.append(td); };
    const num = (v, d) => (v === null || v === undefined) ? "—" : fmt(v, d);
    const verdict = ok => ok === null || ok === undefined ? ["—", ""] : ok ? ["合格", ""] : ["超限", "fail"];
    ["closure-grade", "closure-gnss-a", "closure-gnss-b", "closure-terrain", "closure-leveling-standard", "closure-gnss-rule",
     "closure-ring-sides", "closure-traverse", "closure-edm", "closure-auto-pair",
     "closure-gnss-grade", "closure-edition", "closure-max-n",
     "closure-min-indep", "closure-min-ratio", "closure-min-sessions", "closure-min-hours"].forEach(id => {
      const el = document.getElementById(id);
      el.addEventListener("change", updateReportLinks); el.addEventListener("input", updateReportLinks);
    });
    run.addEventListener("click", async () => {
      run.disabled = true; out.textContent = ""; md.hidden = true; status.textContent = "正在检核…";
      window.ctrlnetClosures = null;
      try {
        const response = await fetch(query(), {headers: {Accept: "application/json"}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
        const pairingLines = () => {
          const pr = data.pairing, pl = [];
          if (!pr) return pl;
          const nm = {traverse: "导线", ranging: "测距往返", trig: "三角高程"};
          ["traverse", "ranging", "trig"].forEach(k => {
            const rp = pr[k]; if (!rp) return;
            const items = rp.routes || rp.pairs || rp.sides || [];
            pl.push("自动配对·" + nm[k] + "：配上 " + items.length + " 项，无法配对 " + (rp.unpaired || []).length + " 项" + ((rp.overridden || []).length ? "，让位于手填 " + rp.overridden.length + " 项" : "") + (rp.note ? "（" + rp.note + "）" : "") + "。");
            (rp.unpaired || []).slice(0, 20).forEach(u => pl.push("  无法配对 " + ((u.pair || u.points || [u.station]) + "").replace(/,/g, "–") + "：" + u.reason));
          });
          if (pr.rules && pr.rules.length) pl.push("配对规则共 " + pr.rules.length + " 条，见 JSON / 报告「自动配对说明」。");
          return pl;
        };
        if (!data.networks.length) { status.textContent = data.pairing ? pairingLines().join("\n") : "当前方案没有水准或 GNSS 三维观测，无闭合差可检核。"; window.ctrlnetClosures = data; return; }
        const lines = [];
        data.networks.forEach(net => {
          if (net.network === "traverse") {
            lines.push("导线（GB 50026-2020 表 3.3.1）：" + net.n_traverses + " 条，" + (net.n_failed ? net.n_failed + " 条超限" : "全部合格") + "。");
            const est = net.angle_estimate;
            if (est) lines.push("测角中误差估值（参考）m_β = " + fmt(est.m_beta_arcsec, 2) + "″（N = " + est.n_routes + "）：" + est.note + "。");
            const wrapT = document.createElement("div"); wrapT.className = "measured-table-wrap";
            const tableT = document.createElement("table"); tableT.className = "measured-table"; tableT.dataset.network = "traverse";
            const trh = document.createElement("tr");
            ["导线", "等级", "类型", "长度 km（限）", "边数（限）", "方位角闭合差 ″（限）", "全长闭合差", "结论"].forEach(h => { const th = document.createElement("th"); th.textContent = h; trh.append(th); });
            const thd = document.createElement("thead"); thd.append(trh); tableT.append(thd);
            const tb = document.createElement("tbody");
            net.traverses.forEach(it => {
              const c = it.checks, cl = c.closure, tr = document.createElement("tr");
              cell(tr, it.name); cell(tr, it.grade); cell(tr, it.kind === "attached" ? "附合" : "闭合");
              cell(tr, fmt(c.length.value_km, 3) + "（" + c.length.limit_km + "）");
              cell(tr, c.sides.value + "（" + c.sides.limit + "）");
              cell(tr, (c.azimuth.f_beta_arcsec >= 0 ? "+" : "") + fmt(c.azimuth.f_beta_arcsec, 1) + "（±" + fmt(c.azimuth.limit_arcsec, 1) + "）");
              cell(tr, cl.short ? "f = " + fmt(cl.f_m, 3) + " m ≤ " + cl.absolute_limit_m + " m（短于表长 1/3）"
                                : (isFinite(cl.relative_denominator) ? "K = 1/" + Math.round(cl.relative_denominator) + "（≥ 1/" + Math.round(cl.limit_denominator) + "）" : "f = 0"));
              cell(tr, it.ok ? "合格" : "超限（" + it.failed.map(k => ({length: "长度", sides: "边数", azimuth: "方位角闭合差", closure: "全长闭合差", angle_sigma: "测角中误差", distance_sigma: "测距中误差", distance_relative: "测距相对中误差"}[k] || k)).join("、") + "）", it.ok ? "" : "fail");
              tb.append(tr);
              const adv = it.advisory.mean_side;
              lines.push(it.name + "：平均边长 " + fmt(adv.value_km, 3) + " km，表 " + adv.table_km + " km（提醒" + (adv.ok ? "：合格" : "：偏大") + "；" + adv.note + "）");
            });
            tableT.append(tb); wrapT.append(tableT); out.append(wrapT);
            return;
          }
          if (net.network === "gnss_height") {
            lines.push("卫星定位高程检验（GB 50026-2020 §4.4.5，Δh ≤ 30√D mm）：" + net.n_checks + " 条检测边；" + (net.n_failed ? net.n_failed + " 项超限" : "没有超限") + "。");
            const tg = document.createElement("table"); tg.className = "measured-table"; tg.dataset.network = "gnss_height";
            const hg = document.createElement("tr"); ["检测边", "D km", "Δh 差 mm（限）", "结论"].forEach(h => { const th = document.createElement("th"); th.textContent = h; hg.append(th); });
            const hdg = document.createElement("thead"); hdg.append(hg); tg.append(hdg);
            const bg = document.createElement("tbody");
            net.checks.forEach(c => {
              const tr = document.createElement("tr");
              cell(tr, c.from + "–" + c.to); cell(tr, fmt(c.d_km, 3)); cell(tr, (c.diff_mm >= 0 ? "+" : "") + fmt(c.diff_mm, 1) + "（" + fmt(c.limit_mm, 1) + "）");
              cell(tr, c.ok ? "合格" : "超限", c.ok ? "" : "fail"); bg.append(tr);
            });
            tg.append(bg); const wrapG = document.createElement("div"); wrapG.className = "measured-table-wrap"; wrapG.append(tg); out.append(wrapG);
            const ct = net.count; lines.push("检测点数 " + ct.value + "，要求不少于 " + ct.required + "：" + (ct.ok ? "合格" : "不足") + "。" + ct.note);
            return;
          }
          if (net.network === "ranging" || net.network === "trig_height") {
            const trig = net.network === "trig_height";
            const tbl = document.createElement("table"); tbl.className = "measured-table"; tbl.dataset.network = net.network;
            const head = trig ? ["边", "D km（限）", "往测 dh m", "返测 dh m", "对向较差 mm（限）", "结论"]
                              : ["边", "等级 / 仪器", "往 / 返测回", "读数较差 mm（限）", "往返较差 mm（限）", "结论"];
            const hr = document.createElement("tr"); head.forEach(h => { const th = document.createElement("th"); th.textContent = h; hr.append(th); });
            const hd = document.createElement("thead"); hd.append(hr); tbl.append(hd);
            const body = document.createElement("tbody");
            const labels = {length: "边长", reciprocal: "对向较差", mode: "观测方式", index_spread: "指标差较差", set_spread: "测回较差",
                            reading_diff: "读数较差", set_diff_forward: "往测测回较差", set_diff_back: "返测测回较差", round_trip: "往返较差"};
            if (trig) {
              lines.push("电磁波测距三角高程（GB 50026-2020 表 4.3.2、4.3.3，" + net.grade + "）：" + net.n_sides + " 条边，" + net.n_loops + " 个环 / 附合路线；" + (net.n_failed ? net.n_failed + " 项超限" : "没有超限") + "。");
              net.sides.forEach(s => {
                const r = s.checks.reciprocal, tr = document.createElement("tr");
                cell(tr, s.name); cell(tr, fmt(s.d_km, 3) + "（" + net.limits.side_km_max + "）"); cell(tr, (s.dh_forward_m >= 0 ? "+" : "") + fmt(s.dh_forward_m, 4));
                cell(tr, s.dh_back_m === null ? "—" : (s.dh_back_m >= 0 ? "+" : "") + fmt(s.dh_back_m, 4));
                cell(tr, r.value === null ? "—" : fmt(r.value, 1) + "（" + fmt(r.limit, 1) + "）");
                cell(tr, s.ok === null ? "—" : s.ok ? "合格" : "超限（" + s.failed.map(k => labels[k] || k).join("、") + "）", s.ok === false ? "fail" : "");
                body.append(tr);
                s.hints.slice(0, -1).forEach(hn => lines.push(s.name + "：提示：" + hn));
              });
              net.loops.forEach(lp => {
                const bad = lp.ok === false || lp.length_ok === false;
                lines.push((lp.kind === "loop" ? "环 " : "附合 ") + lp.route + "：ΣD = " + num(lp.length_km, 3) + " km，W = " + (lp.w_mm >= 0 ? "+" : "") + fmt(lp.w_mm, 1) + " mm，限差 " + num(lp.limit_mm, 1) + " mm"
                  + (lp.length_limit_km ? "，路线长度限值 " + lp.length_limit_km + " km" : "") + "：" + (bad ? "超限" : "合格"));
              });
              if (net.mw && net.mw.value !== null) lines.push("每千米高差全中误差 M_W = " + fmt(net.mw.value, 2) + " mm（N = " + net.mw.n + "，限 " + net.mw.limit + " mm，" + (net.mw.ok ? "合格" : "超限") + "）");
              (net.notes || []).forEach(n => lines.push(n));
            } else {
              lines.push("测距（GB 50026-2020 表 3.3.16）：" + net.n_sides + " 条边，已判定 " + net.n_checked + " 条；" + (net.n_failed ? net.n_failed + " 条超限" : "没有超限") + "。");
              net.sides.forEach(s => {
                const c = s.checks, rt = c.round_trip, tr = document.createElement("tr");
                cell(tr, s.name); cell(tr, s.grade + " / " + s.instrument);
                cell(tr, s.n_forward_sets + " / " + s.n_back_sets + "（要求 " + s.required_sets.forward + " / " + (s.required_sets.back || "—") + "）");
                cell(tr, c.reading_diff.value === null ? "—" : fmt(c.reading_diff.value, 2) + "（" + c.reading_diff.limit + "）");
                cell(tr, rt.value === null ? "—" : (rt.value >= 0 ? "+" : "") + fmt(rt.value, 2) + "（" + fmt(rt.limit, 2) + "）");
                cell(tr, s.ok === null ? "—" : s.ok ? "合格" : "超限（" + s.failed.map(k => labels[k] || k).join("、") + "）", s.ok === false ? "fail" : "");
                body.append(tr);
                s.hints.forEach(hn => lines.push(s.name + "：提示：" + hn));
                if (rt.note) lines.push(s.name + "：" + rt.note);
              });
            }
            tbl.append(body); const wrapE = document.createElement("div"); wrapE.className = "measured-table-wrap"; wrapE.append(tbl); out.append(wrapE);
            return;
          }
          const lev = net.network === "leveling";
          lines.push((lev ? "水准网 " + net.rule : "GNSS 三维网 σ = " + fmt(net.sigma_mm, 2) + " mm（a " + net.a_mm + " mm + b " + net.b_ppm + " ppm × 平均边长 " + fmt(net.mean_baseline_km, 3) + " km）") +
            "：" + (net.n_sync_loops ? "同步环 " + net.n_sync_loops + "、" : "") + "独立环 " + net.n_loops + "、附合路线 " + net.n_routes + "、" + (lev ? "往返/重复测段 " : "重复基线 ") + net.n_repeats +
            "；" + (net.n_failed ? net.n_failed + " 项超限" : "已检核项全部合格") + (net.n_unchecked ? "；" + net.n_unchecked + " 项缺 length_km 未判定" : ""));
          if (!lev && net.sessions && net.sessions.note) lines.push(net.sessions.note);
          else if (!lev && net.sessions && net.sessions.n_sessions) {
            lines.push("观测时段 " + net.sessions.n_sessions + " 个（" + net.sessions.n_labelled + " 条基线有 session"
              + (net.sessions.n_unlabelled ? "，" + net.sessions.n_unlabelled + " 条无 session 各自按独立观测处理" : "") + "）。");
          }
          if (!lev && net.shape) {
            const sh = net.shape;
            let s = "网形：独立边 " + (sh.n_unique_sides || 0) + " 条";
            if (sh.mean_km != null) s += "，平均边长 " + fmt(sh.mean_km, 3) + " km（最短 " + fmt(sh.min_km, 3) + "，最长 " + fmt(sh.max_km, 3) + "）";
            if (sh.nominal_mean_km != null) s += "，表 2 / 自定义上限 " + sh.nominal_mean_km + " km（平均边长 " + (sh.mean_ok ? "合格" : "超限") + "）";
            if (sh.max_span_ok === false) s += "；最长边不宜超过平均边长的 2 倍（提醒）";
            if (sh.min_span_ok === false) s += "；最短边不宜短于平均边长的 2/3（2024，提醒）";
            lines.push(s + "。");
            (sh.notes || []).forEach(n => lines.push(n));
          }
          if (!lev && net.ring_sides) {
            const rs = net.ring_sides;
            lines.push(rs.over.length ? rs.source + "：边数不宜多于 " + rs.limit + " 条（提醒）：" + rs.over.map(o => o.route + "（" + o.n + " 条）").join("；") + "。"
                                      : rs.source + "：" + rs.n_checked + " 个异步环 / 附合路线的边数均不多于 " + rs.limit + " 条。");
          }
          if (!lev && net.table3 && net.table3.n_max) lines.push("边数上限：" + net.table3.n_max + " 条（" + net.table3.source + "，适用于" + net.table3.applies_to + "）。");
          if (!lev && net.layout) {
            const ly = net.layout;
            let s = "布网：独立基线 " + ly.n_independent + " 条（观测 " + ly.n_baselines + "），必要 n−1 = " + ly.n_necessary + "，多余 " + ly.n_redundant;
            if (ly.ratio != null) s += "，J独/J必 = " + fmt(ly.ratio, 2) + (ly.ratio_limit != null ? "（不宜 < " + ly.ratio_limit + "，" + (ly.ratio_ok ? "合格" : "提醒") + "）" : "");
            if (ly.labelled) s += "；各点平均时段 " + fmt(ly.mean_sessions, 2) + "（二次设站 " + ly.n_reoccupied + "/" + ly.n_points + "）";
            if (ly.sessions_ok === false) s += "；时段数不足（提醒）";
            if (ly.session_hours_ok === false) s += "；时段长度不足（提醒）";
            if (ly.min_indep_per_point != null) s += "；每点独立基线 ≥ " + ly.min_indep_per_point + "：" + ly.n_below_degree + " 点不足";
            if (ly.n_spur) s += "；" + ly.n_spur + " 个点只有 0 或 1 条独立基线";
            lines.push(s + "。");
            (ly.notes || []).forEach(n => lines.push(n));
          }
          if (lev && net.terrain_note) lines.push(net.terrain_note);
          if (lev && net.mw_mm !== null) lines.push("每千米全中误差 M_W = " + fmt(net.mw_mm, 2) + " mm（" + net.mw_loops + " 个环" + (net.mw_includes_routes ? "及附合路线" : "") + (net.mw_applicable ? "" : "，环数 ≤ 20 仅供参考") + "）");
          const wrap = document.createElement("div"); wrap.className = "measured-table-wrap";
          const table = document.createElement("table"); table.className = "measured-table"; table.dataset.network = net.network;
          const head = lev ? ["类型", "路线", "测段", "L km", "W mm", "限差 mm", "结论"]
                           : ["类型", "路线", "n", "W_X", "W_Y", "W_Z", "W_S mm", "限差 分量/W_S", "结论"];
          const thr = document.createElement("tr"); head.forEach(h => { const th = document.createElement("th"); th.textContent = h; thr.append(th); });
          const thead = document.createElement("thead"); thead.append(thr); table.append(thead);
          const body = document.createElement("tbody");
          net.loops.forEach(lp => {
            const tr = document.createElement("tr"); const [v, cls] = verdict(lp.ok);
            cell(tr, lp.kind === "sync_loop" ? "同步环" + (lp.session ? "（" + lp.session + "）" : "")
              : lp.kind === "loop" ? (!lev && net.sessions && net.sessions.n_sessions ? "异步环" : "环") : "附合"); cell(tr, lp.route);
            cell(tr, String(lp.n) + (lp.n_limit != null ? " / " + lp.n_limit : ""));
            if (lev) { cell(tr, num(lp.length_km, 3)); cell(tr, num(lp.w_mm, 1)); cell(tr, num(lp.limit_mm, 1)); }
            else { cell(tr, num(lp.wx_mm, 1)); cell(tr, num(lp.wy_mm, 1)); cell(tr, num(lp.wz_mm, 1)); cell(tr, num(lp.ws_mm, 1));
                   cell(tr, num(lp.limit_component_mm, 1) + " / " + num(lp.limit_mm, 1)); }
            if (!lev && !lp.ok && (lp.n_ok === false || lp.w_ok === false)) {
              const bits = [];
              if (lp.n_ok === false) bits.push("边数 " + lp.n + "＞" + lp.n_limit);
              if (lp.w_ok === false) bits.push("闭合差");
              cell(tr, "超限（" + bits.join("，") + "）", cls);
            } else cell(tr, v, cls);
            body.append(tr);
          });
          net.repeats.forEach(rp => {
            const tr = document.createElement("tr"); const [v, cls] = verdict(rp.ok);
            cell(tr, lev ? (rp.opposite ? "往返" : "重复") : "重复基线"); cell(tr, rp.from + " – " + rp.to + "（" + rp.ids.join(" / ") + "）"); cell(tr, "1");
            if (lev) { cell(tr, num(rp.length_km, 3)); cell(tr, num(rp.w_mm, 1)); cell(tr, num(rp.limit_mm, 1)); }
            else { cell(tr, ""); cell(tr, ""); cell(tr, ""); cell(tr, "d_s " + num(rp.ds_mm, 1)); cell(tr, num(rp.limit_mm, 1)); }
            cell(tr, v, cls); body.append(tr);
          });
          table.append(body); wrap.append(table); out.append(wrap);
        });
        pairingLines().forEach(l => lines.push(l));
        status.textContent = lines.join("\n");
        md.href = query("md"); md.hidden = false;
        window.ctrlnetClosures = data;
      } catch (err) {
        status.textContent = "闭合差检核失败：" + err.message;
        window.ctrlnetClosures = {error: err.message};
      } finally {
        run.disabled = false;
      }
    });
  }

  // field observation plan / polar stakeout sheet (grid → total-station readings)
  function setupPlan() {
    const panel = document.getElementById("plan-panel"), st = document.getElementById("plan-station");
    const bs = document.getElementById("plan-backsight"), run = document.getElementById("plan-run");
    const status = document.getElementById("plan-status"), out = document.getElementById("plan-result");
    const csv = document.getElementById("plan-csv"), md = document.getElementById("plan-md");
    const fill = () => {
      const names = (state.project.points || []).map(p => p.name).filter(Boolean).sort();
      [st, bs].forEach((sel, i) => {
        const keep = sel.value; sel.textContent = "";
        const first = document.createElement("option"); first.value = ""; first.textContent = i ? "" : "（方案观测计划）"; sel.append(first);
        names.forEach(n => { const o = document.createElement("option"); o.value = o.textContent = n; sel.append(o); });
        if (names.includes(keep)) sel.value = keep;
      });
    };
    panel.addEventListener("toggle", () => { if (panel.open) fill(); });
    const query = (fmt) => "/api/plan?scenario=" + encodeURIComponent(state.selectedScenario) +
      (st.value ? "&station=" + encodeURIComponent(st.value) + "&backsight=" + encodeURIComponent(bs.value) : "") +
      "&hi=" + encodeURIComponent(document.getElementById("plan-hi").value || "0") +
      "&ht=" + encodeURIComponent(document.getElementById("plan-ht").value || "0") +
      "&surface=" + encodeURIComponent(document.getElementById("plan-surface").value) + (fmt ? "&format=" + fmt : "");
    const num = (v, d) => (v === null || v === undefined) ? "—" : fmt(v, d);
    run.addEventListener("click", async () => {
      run.disabled = true; out.textContent = ""; csv.hidden = md.hidden = true; status.textContent = "正在计算…";
      window.ctrlnetPlan = null;
      try {
        const response = await fetch(query(), {headers: {Accept: "application/json"}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || ("HTTP " + response.status));
        const notes = [];
        data.stations.forEach(sheet => {
          const h = document.createElement("h4"); h.className = "plan-station";
          h.textContent = "测站 " + sheet.station + "（后视 " + sheet.backsight + "）"; out.append(h);
          sheet.notes.forEach(n => notes.push(sheet.station + "：" + n));
          const wrap = document.createElement("div"); wrap.className = "measured-table-wrap";
          const table = document.createElement("table"); table.className = "measured-table"; table.dataset.station = sheet.station;
          const thr = document.createElement("tr");
          ["目标", "水平角", "网格方位", "平距 m", "斜距 m", "天顶距"].forEach(t => { const th = document.createElement("th"); th.textContent = t; thr.append(th); });
          const thead = document.createElement("thead"); thead.append(thr); table.append(thead);
          const body = document.createElement("tbody");
          sheet.rows.forEach(r => {
            const tr = document.createElement("tr");
            [r.target + (r.backsight ? "（后视）" : ""), r.angle_dms, r.grid_bearing_dms, num(r.horizontal_m, 4), num(r.slope_m, 4),
             r.zenith_deg === null ? "—" : r.zenith_dms].forEach(t => { const td = document.createElement("td"); td.textContent = t; tr.append(td); });
            body.append(tr);
          });
          table.append(body); wrap.append(table); out.append(wrap);
        });
        const uniq = [...new Set(notes)];
        status.textContent = (data.mode === "stakeout" ? "放样表" : "观测计划") + "：" + data.n_stations + " 个测站、" + data.n_rows +
          " 行；归算面 " + data.surface + (uniq.length ? "\n" + uniq.join("\n") : "");
        csv.href = query("csv"); md.href = query("md"); csv.hidden = md.hidden = false;
        window.ctrlnetPlan = data;
      } catch (err) {
        status.textContent = "生成失败：" + err.message;
        window.ctrlnetPlan = {error: err.message};
      } finally {
        run.disabled = false;
      }
    });
  }

  async function boot() {
    try {
      const project = await getJSON("/api/project");
      state.project = project;
      state.scenarios = project.scenarios || [];
      state.selectedScenario = project.selected_scenario;
      buildScenarioOptions();
      renderTopStats(project.summary, currentScenario());
      fitInitialView(project);
      bindMapEvents();
      const layers = await getJSON("/api/layers?terrain=false&scenario=" + encodeURIComponent(state.selectedScenario));
      state.layers = layers;
      addLayerGroups(layers);
      setEllipseLabels(layers);
      await refreshTerrain();
      bindButtons();
      await setupDashboardBasemaps();
      setupVersionList();
      setupMeasured();
      setupClosures();
      setupPlan();
      setupProjectCrs();
      setupHelmert();
      updateReportLinks();
      await loadRegistration();
      document.getElementById("loading").classList.add("hidden");
      window.ctrlnetApp = {
        showProfile: showProfile,
        loadRegistration: loadRegistration,
        switchScenario: switchScenario,
        state: state,
        map: map,
      };
      window.ctrlnetBooted = true;
      window.ctrlnetScenarioReady = state.selectedScenario;
      if (!window.ctrlnetReady) {
        window.setTimeout(function () { window.ctrlnetReady = true; }, 900);
      }
    } catch (error) {
      document.getElementById("loading").classList.add("hidden");
      showError("页面初始化失败：" + error.message);
      console.error(error);
      window.ctrlnetBooted = true;
      window.ctrlnetReady = true;
    }
  }

  boot();
})();
