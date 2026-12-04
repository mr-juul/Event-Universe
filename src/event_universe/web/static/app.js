// Control Center behaviour. Progressive enhancement only: every page works without JavaScript.
(function () {
  "use strict";
  var root = document.documentElement;
  var stored = null;
  try { stored = localStorage.getItem("eu-theme"); } catch (e) { /* storage disabled */ }
  if (stored === "dark" || stored === "light") { root.setAttribute("data-theme", stored); }

  document.addEventListener("click", function (event) {
    var themeButton = event.target.closest("[data-theme-toggle]");
    if (themeButton) {
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("eu-theme", next); } catch (e) { /* ignore */ }
      return;
    }
    if (event.target.closest("[data-menu-toggle]")) {
      document.body.classList.toggle("nav-open");
      return;
    }
    if (document.body.classList.contains("nav-open") && !event.target.closest(".sidebar")) {
      document.body.classList.remove("nav-open");
    }
    var preview = event.target.closest("[data-preview]");
    if (preview) {
      // Unknown-rights images are only shown on explicit request and are never stored or republished.
      event.preventDefault();
      var img = document.createElement("img");
      img.src = preview.getAttribute("data-preview");
      img.alt = preview.getAttribute("data-alt") || "Image candidate";
      img.referrerPolicy = "no-referrer";
      img.loading = "lazy";
      preview.replaceWith(img);
    }
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    var message = form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) { event.preventDefault(); return; }
    var button = form.querySelector("button[type=submit]:not([data-keep])");
    if (button) { setTimeout(function () { button.disabled = true; button.classList.add("busy"); }, 0); }
  });

  document.addEventListener("change", function (event) {
    var input = event.target;
    if (input.matches("[data-autosubmit]") && input.form) { input.form.submit(); }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "/" && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      var search = document.querySelector("[data-global-search]");
      if (search) { event.preventDefault(); search.focus(); }
    }
  });
})();

// Geographic dashboard: interactive Web Mercator map (pan, zoom, select, drag center and radius with live preview).
// No third-party code. Base-map tiles are drawn only when the server passes an approved tile URL.
(function () {
  "use strict";
  var host = document.querySelector("[data-geomap]");
  var source = document.getElementById("geo-data");
  if (!host || !source || !window.fetch) { return; }
  var data = JSON.parse(source.textContent);
  var NS = "http://www.w3.org/2000/svg";
  var R = 6371.0088;
  var W = 900, H = 600, zoom = 3, cx = 0.5, cy = 0.3;
  var form = document.querySelector("[data-geo-edit]");
  var selected = null;
  data.sites.forEach(function (s) { if (s.id === data.selected) { selected = s; } });
  var edit = data.editable && selected && form ? { lat: selected.lat, lon: selected.lon, r: selected.radius_km } : null;

  function rad(d) { return d * Math.PI / 180; }
  function project(lat, lon) {
    var s = Math.sin(rad(Math.max(Math.min(lat, 85), -85)));
    return [(lon + 180) / 360, 0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)];
  }
  function unproject(x, y) {
    var n = Math.PI - 2 * Math.PI * y;
    return [180 / Math.PI * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n))), x * 360 - 180];
  }
  function world() { return 256 * Math.pow(2, zoom); }
  function toScreen(lat, lon) {
    var p = project(lat, lon);
    return [(p[0] - cx) * world() + W / 2, (p[1] - cy) * world() + H / 2];
  }
  function fromScreen(x, y) { return unproject(cx + (x - W / 2) / world(), cy + (y - H / 2) / world()); }
  function haversine(a, b, c, d) {
    var p = rad(c - a), q = rad(d - b);
    var h = Math.pow(Math.sin(p / 2), 2) + Math.cos(rad(a)) * Math.cos(rad(c)) * Math.pow(Math.sin(q / 2), 2);
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
  }
  function destination(lat, lon, bearing, km) {
    var p1 = rad(lat), l1 = rad(lon), t = rad(bearing), d = km / R;
    var p2 = Math.asin(Math.sin(p1) * Math.cos(d) + Math.cos(p1) * Math.sin(d) * Math.cos(t));
    var l2 = l1 + Math.atan2(Math.sin(t) * Math.sin(d) * Math.cos(p1), Math.cos(d) - Math.sin(p1) * Math.sin(p2));
    return [p2 * 180 / Math.PI, ((l2 * 180 / Math.PI) + 540) % 360 - 180];
  }
  function circle(lat, lon, km) {
    var ring = [];
    for (var i = 0; i <= 72; i++) { var p = destination(lat, lon, i * 5, km); ring.push([p[1], p[0]]); }
    return ring;
  }
  function el(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function path(ring) {
    return ring.map(function (p, i) { var s = toScreen(p[1], p[0]); return (i ? "L" : "M") + s[0].toFixed(1) + " " + s[1].toFixed(1); }).join("") + "Z";
  }

  var svg = el("svg", { "class": "geo-live-map", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Interactive map of site coverage" });
  host.innerHTML = "";
  host.appendChild(svg);
  var controls = document.createElement("div");
  controls.className = "geo-controls";
  [["+", 1], ["\u2212", -1], ["Fit", 0]].forEach(function (b) {
    var button = document.createElement("button");
    button.type = "button"; button.className = "btn sm"; button.textContent = b[0];
    button.addEventListener("click", function () { if (b[1]) { zoomAt(W / 2, H / 2, b[1]); } else { fit(); } });
    controls.appendChild(button);
  });
  host.appendChild(controls);

  function fit() {
    var xs = [], ys = [];
    var sites = selected ? [selected] : data.sites;
    sites.forEach(function (s) { s.outline.forEach(function (p) { var q = project(p[1], p[0]); xs.push(q[0]); ys.push(q[1]); }); });
    if (!xs.length) { xs = [project(54.5, 8)[0], project(57.8, 15.2)[0]]; ys = [project(57.8, 8)[1], project(54.5, 8)[1]]; }
    var x0 = Math.min.apply(null, xs), x1 = Math.max.apply(null, xs), y0 = Math.min.apply(null, ys), y1 = Math.max.apply(null, ys);
    cx = (x0 + x1) / 2; cy = (y0 + y1) / 2;
    zoom = Math.log2(Math.min(W / Math.max(x1 - x0, 1e-6), H / Math.max(y1 - y0, 1e-6)) / 256) - 0.25;
    zoom = Math.max(2, Math.min(17, zoom));
    draw();
  }
  function zoomAt(x, y, delta) {
    var before = fromScreen(x, y);
    zoom = Math.max(2, Math.min(17, zoom + delta));
    var p = project(before[0], before[1]);
    cx = p[0] - (x - W / 2) / world(); cy = p[1] - (y - H / 2) / world();
    draw();
  }

  function drawTiles(layer) {
    if (!data.tiles) { return; }
    var z = Math.max(0, Math.min(18, Math.round(zoom))), n = Math.pow(2, z), size = world() / n;
    var left = cx * n - W / 2 / size, top = cy * n - H / 2 / size;
    for (var tx = Math.floor(left); tx <= Math.floor(left + W / size); tx++) {
      for (var ty = Math.max(0, Math.floor(top)); ty <= Math.min(n - 1, Math.floor(top + H / size)); ty++) {
        var wrapped = ((tx % n) + n) % n;
        var url = data.tiles.url.replace("{z}", z).replace("{x}", wrapped).replace("{y}", ty);
        el("image", { href: url, x: ((tx - left) * size).toFixed(1), y: ((ty - top) * size).toFixed(1),
          width: (size + 0.5).toFixed(1), height: (size + 0.5).toFixed(1), preserveAspectRatio: "none" }, layer);
      }
    }
  }
  function drawGrid(layer) {
    var nw = fromScreen(0, 0), se = fromScreen(W, H);
    var span = Math.max(nw[0] - se[0], se[1] - nw[1]);
    var step = span > 20 ? 5 : span > 6 ? 1 : span > 2 ? 0.5 : span > 0.6 ? 0.1 : 0.05;
    for (var lon = Math.floor(nw[1] / step) * step; lon <= se[1]; lon += step) {
      var x = toScreen(nw[0], lon)[0];
      el("line", { "class": "geo-grid", x1: x, x2: x, y1: 0, y2: H }, layer);
      el("text", { "class": "geo-grid-label", x: x + 3, y: H - 6 }, layer).textContent = (+lon.toFixed(2)) + "\u00b0E";
    }
    for (var lat = Math.floor(se[0] / step) * step; lat <= nw[0]; lat += step) {
      var y = toScreen(lat, nw[1])[1];
      el("line", { "class": "geo-grid", x1: 0, x2: W, y1: y, y2: y }, layer);
      el("text", { "class": "geo-grid-label", x: 4, y: y - 3 }, layer).textContent = (+lat.toFixed(2)) + "\u00b0N";
    }
  }

  function drawLand(layer) {
    var map = data.basemap;
    if (!map) { return; }
    [["geo-neighbour", map.neighbours || []], ["geo-land", map.land || []]].forEach(function (group) {
      group[1].forEach(function (ring) { el("path", { d: path(ring), "class": group[0] }, layer); });
    });
  }
  function drawTowns(layer) {
    if (!data.basemap) { return; }
    data.basemap.towns.forEach(function (t) {
      var p = toScreen(t.lat, t.lon);
      if (p[0] < -50 || p[0] > W + 50 || p[1] < -20 || p[1] > H + 20) { return; }
      el("circle", { cx: p[0], cy: p[1], r: 2, "class": "geo-town" }, layer);
      el("text", { x: p[0] + 4, y: p[1] + 3, "class": "geo-town-label" }, layer).textContent = t.name;
    });
  }

  function draw() {
    while (svg.firstChild) { svg.removeChild(svg.firstChild); }
    el("rect", { "class": "geo-sea", width: W, height: H }, svg);
    var land = el("g", {}, svg); drawLand(land);
    var base = el("g", {}, svg); drawTiles(base);
    var grid = el("g", {}, svg); drawGrid(grid);
    var towns = el("g", {}, svg); drawTowns(towns);
    data.sites.forEach(function (s) {
      var area = el("path", { d: path(s.outline), fill: s.color, stroke: s.color,
        "class": "geo-area" + (s.active ? "" : " inactive") + (selected && s.id === selected.id ? " selected" : "") }, svg);
      el("title", {}, area).textContent = (s.name || s.domain) + " \u00b7 " + s.radius_km + " km \u00b7 " + s.events + " events";
      area.addEventListener("click", function () { if (!moved) { window.location.href = "/geography?site=" + encodeURIComponent(s.id); } });
    });
    if (edit) {
      el("path", { d: path(circle(edit.lat, edit.lon, edit.r)), "class": "geo-proposed" }, svg);
    }
    data.venues.forEach(function (v) {
      var p = toScreen(v.lat, v.lon);
      var dot = el("circle", { cx: p[0], cy: p[1], r: 2.5, "class": "geo-venue" + (v.sites.length ? "" : " uncovered") }, svg);
      el("title", {}, dot).textContent = v.name;
    });
    data.events.forEach(function (e) {
      var p = toScreen(e.lat, e.lon);
      var dot = el("circle", { cx: p[0], cy: p[1], r: 3.5,
        "class": "geo-event" + (e.sites.length > 1 ? " multi" : e.sites.length ? "" : " uncovered") }, svg);
      el("title", {}, dot).textContent = e.title + " \u00b7 " + e.sites.length + " site(s)";
    });
    data.sites.forEach(function (s) {
      var p = toScreen(s.lat, s.lon);
      el("circle", { cx: p[0], cy: p[1], r: 5, fill: s.color, "class": "geo-center" }, svg);
      el("text", { x: p[0] + 8, y: p[1] - 8, "class": "geo-label" }, svg).textContent = s.name || s.domain;
    });
    if (edit) { drawHandles(); }
    if (data.tiles && data.tiles.attribution) {
      el("text", { x: W - 6, y: H - 6, "class": "geo-attribution", "text-anchor": "end" }, svg).textContent = data.tiles.attribution;
    }
  }

  // -- panning and zooming
  var drag = null, moved = false;
  svg.addEventListener("pointerdown", function (ev) {
    if (ev.target.getAttribute("data-handle")) { return; }
    drag = { x: ev.clientX, y: ev.clientY, cx: cx, cy: cy }; moved = false;
  });
  window.addEventListener("pointermove", function (ev) {
    if (handle) { moveHandle(ev); return; }
    if (!drag) { return; }
    var k = W / svg.getBoundingClientRect().width;
    var dx = (ev.clientX - drag.x) * k, dy = (ev.clientY - drag.y) * k;
    if (Math.abs(dx) + Math.abs(dy) > 3) { moved = true; }
    cx = drag.cx - dx / world(); cy = drag.cy - dy / world();
    draw();
  });
  window.addEventListener("pointerup", function () {
    if (handle) { handle = null; schedulePreview(); }
    drag = null;
    setTimeout(function () { moved = false; }, 0);
  });
  svg.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var box = svg.getBoundingClientRect(), k = W / box.width;
    zoomAt((ev.clientX - box.left) * k, (ev.clientY - box.top) * k, ev.deltaY < 0 ? 0.5 : -0.5);
  }, { passive: false });

  // -- editing the selected site
  var handle = null, live = null, timer = null;
  function svgPoint(ev) {
    var box = svg.getBoundingClientRect(), k = W / box.width;
    return fromScreen((ev.clientX - box.left) * k, (ev.clientY - box.top) * k);
  }
  function drawHandles() {
    var c = toScreen(edit.lat, edit.lon);
    var east = destination(edit.lat, edit.lon, 90, edit.r), e = toScreen(east[0], east[1]);
    el("line", { x1: c[0], y1: c[1], x2: e[0], y2: e[1], "class": "geo-radius-line" }, svg);
    el("text", { x: (c[0] + e[0]) / 2, y: c[1] - 6, "class": "geo-label", "text-anchor": "middle" }, svg).textContent = edit.r.toFixed(1) + " km";
    [["center", c], ["radius", e]].forEach(function (h) {
      var node = el("circle", { cx: h[1][0], cy: h[1][1], r: 8, "class": "geo-handle " + h[0], "data-handle": h[0], tabindex: 0 }, svg);
      el("title", {}, node).textContent = h[0] === "center" ? "Drag to move the center" : "Drag to change the radius";
      node.addEventListener("pointerdown", function (ev) { ev.stopPropagation(); ev.preventDefault(); handle = h[0]; });
    });
  }
  function moveHandle(ev) {
    var p = svgPoint(ev);
    if (handle === "center") { edit.lat = +p[0].toFixed(6); edit.lon = +p[1].toFixed(6); }
    else { edit.r = Math.max(1, Math.min(1000, Math.round(haversine(edit.lat, edit.lon, p[0], p[1]) * 2) / 2)); }
    syncForm(); draw();
  }
  function field(name) { return form ? form.querySelector("[name=" + name + "]") : null; }
  function syncForm() {
    field("lat").value = edit.lat.toFixed(6); field("lon").value = edit.lon.toFixed(6);
    field("radius_km").value = edit.r;
    var slider = form.querySelector("[data-radius-slider]");
    if (slider) { slider.value = Math.min(edit.r, +slider.max); }
  }
  function schedulePreview() {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var url = "/geography/api/preview?site=" + encodeURIComponent(selected.id) + "&lat=" + edit.lat + "&lon=" + edit.lon + "&radius_km=" + edit.r;
      fetch(url, { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (p) {
        if (!live) { live = document.createElement("div"); live.className = "notice geo-live"; live.setAttribute("role", "status"); form.appendChild(live); }
        live.textContent = p.error ? p.error : p.unchanged ? "No change from the saved coverage." :
          "Live preview: linked events " + p.linked_before + " \u2192 " + p.linked_after + " (+" + p.entering + " / \u2212" + p.leaving +
          "), venues +" + p.venues_entering + " / \u2212" + p.venues_leaving + ". Click \u201cPreview consequences\u201d to review and save.";
      }).catch(function () { /* the form still works without the live preview */ });
    }, 250);
  }
  if (edit) {
    form.addEventListener("input", function (ev) {
      var t = ev.target, v = parseFloat(String(t.value).replace(",", "."));
      if (!isFinite(v)) { return; }
      if (t.matches("[data-radius-slider]")) { edit.r = v; field("radius_km").value = v; }
      else if (t.name === "radius_km") { edit.r = Math.max(0.5, v); }
      else if (t.name === "lat") { edit.lat = v; }
      else if (t.name === "lon") { edit.lon = v; }
      draw(); schedulePreview();
    });
  }
  W = Math.round(Math.max(320, host.clientWidth || 900));
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  if (edit) {
    edit.lat = parseFloat(field("lat").value) || edit.lat;
    edit.lon = parseFloat(field("lon").value) || edit.lon;
    edit.r = parseFloat(field("radius_km").value) || edit.r;
  }
  fit();
})();

// Coverage map: simple static tile background for /coverage page (equirectangular projection, no zoom).
(function () {
  "use strict";
  var container = document.querySelector("[data-coverage-map]");
  if (!container) { return; }
  var svg = container.querySelector("svg");
  if (!svg) { return; }
  var dataEl = container.querySelector("[data-coverage-tiles]");
  if (!dataEl) { return; }
  var data = JSON.parse(dataEl.textContent);
  if (!data || !(data.url || (data.tiles && data.tiles.url))) { return; }
  var tilesUrl = data.url || data.tiles.url;
  var tilesAttribution = data.attribution || (data.tiles && data.tiles.attribution) || "";
  
  // Create a canvas layer for tiles behind the SVG.
  var canvas = document.createElement("canvas");
  var ctx = canvas.getContext("2d");
  if (!ctx) { return; }
  
  var W = svg.clientWidth || 900;
  var H = svg.clientHeight || 600;
  canvas.width = W;
  canvas.height = H;
  canvas.style.position = "absolute";
  canvas.style.top = "0";
  canvas.style.left = "0";
  canvas.style.zIndex = "0";
  
  var svgParent = svg.parentNode;
  if (svgParent.style.position !== "absolute" && svgParent.style.position !== "relative") {
    svgParent.style.position = "relative";
  }
  svgParent.insertBefore(canvas, svg);
  svg.style.position = "relative";
  svg.style.zIndex = "1";
  
  // Simple tile loading: fetch tiles for a few visible tile positions.
  // Equirectangular projection: map longitude/latitude directly to viewport x/y.
  var minLat = -90, maxLat = 90, minLon = -180, maxLon = 180;
  var tileSize = 256;
  
  function latLonToTile(lat, lon, zoom) {
    var n = Math.pow(2, zoom);
    var x = Math.floor((lon + 180) / 360 * n);
    var y = Math.floor((90 - lat) / 180 * n);
    return { x: x, y: y, z: zoom };
  }
  
  function drawTile(tileX, tileY, zoom) {
    var img = new Image();
    img.crossOrigin = "anonymous";
    img.onerror = function () { /* skip failed tiles */ };
    img.onload = function () {
      // Map tile position to canvas.
      // For equirectangular, we need to convert tile coords back to lat/lon, then to canvas coords.
      var n = Math.pow(2, zoom);
      var lat1 = 90 - (tileY / n) * 180;
      var lat2 = 90 - ((tileY + 1) / n) * 180;
      var lon1 = (tileX / n) * 360 - 180;
      var lon2 = ((tileX + 1) / n) * 360 - 180;
      
      // Map to canvas: treat viewport as -180..180 lon, 90..-90 lat (top to bottom).
      var pixX = ((lon1 + 180) / 360) * W;
      var pixY = ((90 - lat1) / 180) * H;
      var pixW = ((lon2 - lon1) / 360) * W;
      var pixH = ((lat1 - lat2) / 180) * H;
      
      ctx.drawImage(img, pixX, pixY, pixW, pixH);
    };
    img.src = tilesUrl.replace("{z}", zoom).replace("{x}", tileX).replace("{y}", tileY);
  }
  
  // Load tiles at zoom level 3 (covers entire Denmark).
  var zoom = 3;
  for (var ty = 0; ty < Math.pow(2, zoom); ty++) {
    for (var tx = 0; tx < Math.pow(2, zoom); tx++) {
      drawTile(tx, ty, zoom);
    }
  }
  
  // Draw attribution.
  if (tilesAttribution) {
    var attr = document.createElement("div");
    attr.style.position = "absolute";
    attr.style.bottom = "2px";
    attr.style.right = "2px";
    attr.style.fontSize = "10px";
    attr.style.backgroundColor = "rgba(255,255,255,0.8)";
    attr.style.padding = "2px 4px";
    attr.style.borderRadius = "2px";
    attr.style.zIndex = "2";
    attr.innerHTML = tilesAttribution;
    svgParent.appendChild(attr);
  }
})();

// Orkestrering: interactive flow (zoom, pan, drag boxes, click for details) kept live from /orchestration/state.
(function () {
  "use strict";
  var stage = document.querySelector("[data-af-stage]");
  var source = document.getElementById("af-data");
  if (!stage || !source || !window.fetch) { return; }
  var NS = "http://www.w3.org/2000/svg";
  var data = JSON.parse(source.textContent);
  var editable = stage.getAttribute("data-editable") === "1";
  var csrf = stage.getAttribute("data-csrf") || "";
  var W = data.size.w, H = data.size.h;
  var panel = document.querySelector("[data-af-panel]");
  var feed = document.querySelector("[data-af-feed]");
  var selected = null, vb = null, svg = null, dragging = null, panning = null, moved = false, downNode = null;

  function el(name, attrs, parent, text) {
    var n = document.createElementNS(NS, name);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text !== undefined) { n.textContent = text; }
    if (parent) { parent.appendChild(n); }
    return n;
  }
  function byId() { var m = {}; data.nodes.forEach(function (n) { m[n.id] = n; }); return m; }
  function curve(a, b) {
    if (Math.abs(a.x - b.x) < W * 0.6) {
      var down = b.y > a.y, x0 = a.x + W / 2, x1 = b.x + W / 2;
      var y0 = down ? a.y + H : a.y, y1 = down ? b.y : b.y + H, mid = (y0 + y1) / 2;
      return "M" + x0 + " " + y0 + " C" + x0 + " " + mid + " " + x1 + " " + mid + " " + x1 + " " + y1;
    }
    var left = a.x < b.x;
    var sx = left ? a.x + W : a.x, sy = a.y + H / 2, ex = left ? b.x : b.x + W, ey = b.y + H / 2;
    var bend = Math.max(40, Math.abs(ex - sx) / 2) * (left ? 1 : -1);
    return "M" + sx + " " + sy + " C" + (sx + bend) + " " + sy + " " + (ex - bend) + " " + ey + " " + ex + " " + ey;
  }
  function bounds() {
    var xs = data.nodes.map(function (n) { return n.x; }), ys = data.nodes.map(function (n) { return n.y; });
    var x0 = Math.min.apply(null, xs.concat([data.hub.x - 40])), y0 = Math.min.apply(null, ys.concat([data.hub.y - 40]));
    var x1 = Math.max.apply(null, xs) + W, y1 = Math.max.apply(null, ys) + H;
    return { x: x0 - 30, y: y0 - 20, w: x1 - x0 + 60, h: y1 - y0 + 50 };
  }
  function applyView() { svg.setAttribute("viewBox", [vb.x, vb.y, vb.w, vb.h].join(" ")); }

  function draw() {
    var keep = vb;
    stage.innerHTML = "";
    svg = el("svg", { "class": "af-svg af-live-svg", role: "img", "aria-label": "Agenternes arbejde som flow" }, stage);
    stage.insertAdjacentHTML("afterbegin", "");
    var defs = el("defs", {}, svg);
    var f = el("filter", { id: "af-glow", x: "-40%", y: "-40%", width: "180%", height: "180%" }, defs);
    el("feGaussianBlur", { stdDeviation: "6", result: "b" }, f);
    var merge = el("feMerge", {}, f); el("feMergeNode", { "in": "b" }, merge); el("feMergeNode", { "in": "SourceGraphic" }, merge);
    var g = el("linearGradient", { id: "af-edge", x1: "0", x2: "1" }, defs);
    el("stop", { offset: "0", "stop-color": "#5b6cff" }, g); el("stop", { offset: "1", "stop-color": "#22d3ee" }, g);
    var nodes = byId(), hub = data.hub;
    var spokes = el("g", {}, svg), edges = el("g", {}, svg), boxes = el("g", {}, svg);
    data.nodes.forEach(function (n) {
      if (!n.agents.length) { return; }
      el("path", { "class": "af-spoke" + (n.run ? " af-spoke-live" : ""), "data-spoke": n.id,
        d: "M" + hub.x + " " + (hub.y + 22) + " C" + hub.x + " " + (hub.y + 70) + " " + (n.x + W / 2) + " " + (n.y - 50) + " " + (n.x + W / 2) + " " + n.y }, spokes);
    });
    data.edges.forEach(function (e) {
      var d = curve(nodes[e[0]], nodes[e[1]]);
      var grp = el("g", { "data-edge": e[0] + ">" + e[1] }, edges);
      el("path", { "class": "af-edge" + (e[2] ? " af-flow" : "") + (e[3] ? " af-hot" : ""), d: d }, grp);
      var count = e[3] ? 3 : e[2] ? 1 : 0;
      for (var i = 0; i < count; i++) {
        var c = el("circle", { "class": "af-dot" + (e[3] ? " af-dot-hot" : ""), r: e[3] ? 3.2 : 2.4 }, grp);
        el("animateMotion", { dur: (e[3] ? 1.8 : 4.5) + "s", begin: (i * 0.6) + "s", repeatCount: "indefinite", path: d }, c);
      }
    });
    var hg = el("g", { "class": "af-hub" + (hub.busy ? " af-hub-busy" : "") }, svg);
    el("circle", { cx: hub.x, cy: hub.y, r: 22 }, hg);
    el("text", { x: hub.x, y: hub.y + 4, "text-anchor": "middle", "class": "af-hub-icon" }, hg, "\u25CE");
    el("text", { x: hub.x + 32, y: hub.y - 3, "class": "af-title" }, hg, "Orkestrator");
    el("text", { x: hub.x + 32, y: hub.y + 13, "class": "af-sub" }, hg, hub.busy + " agent(er) arbejder nu");
    data.nodes.forEach(function (n) {
      var a = el("g", { "class": "af-node " + n.cls + (selected === n.id ? " af-selected" : "") + (editable ? " af-draggable" : ""),
        "data-node": n.id, tabindex: "0", role: "button", "aria-label": n.title }, boxes);
      el("title", {}, a, n.title + ": " + n.run + " i gang, " + n.wait + " venter, " + n.done + " k\u00f8rsler i dag");
      el("rect", { x: n.x, y: n.y, width: W, height: H, rx: 12 }, a);
      el("rect", { "class": "af-bar", x: n.x, y: n.y + 10, width: 3, height: H - 20, rx: 1.5 }, a);
      el("text", { x: n.x + 14, y: n.y + 21, "class": "af-title" }, a, n.title);
      el("text", { x: n.x + 14, y: n.y + 37, "class": "af-sub" }, a, n.sub);
      var b = el("text", { x: n.x + 14, y: n.y + 57, "class": "af-badges" }, a);
      var any = false;
      [["run", "af-b-run", "\u25B6 "], ["wait", "af-b-wait", "\u25F7 "], ["done", "af-b-done", "\u2713 "], ["fail", "af-b-fail", "\u2715 "]]
        .forEach(function (k) { if (n[k[0]]) { any = true; el("tspan", { "class": k[1] }, b, k[2] + n[k[0]] + "  "); } });
      if (!any) { el("tspan", { "class": "af-b-idle" }, b, "hviler"); }
      el("text", { x: n.x + W - 10, y: n.y + 24, "text-anchor": "end", "class": "af-num" }, a, String(n.value));
      el("text", { x: n.x + W - 10, y: n.y + 57, "text-anchor": "end", "class": "af-numcap" }, a, n.label);
      if (n.ai) { el("text", { x: n.x + W - 10, y: n.y + 41, "text-anchor": "end", "class": "af-ai" }, a, "AI"); }
    });
    vb = keep || bounds();
    applyView();
  }

  function ago(iso) {
    if (!iso) { return ""; }
    var s = (Date.now() - new Date(iso).getTime()) / 1000;
    return s < 90 ? Math.max(1, Math.round(s)) + " sek" : s < 5400 ? Math.round(s / 60) + " min" : Math.round(s / 3600) + " t";
  }
  function esc(t) { var d = document.createElement("div"); d.textContent = t == null ? "" : String(t); return d.innerHTML; }
  function showPanel() {
    if (!panel) { return; }
    var n = selected && byId()[selected];
    if (!n) { panel.hidden = true; return; }
    var jobs = n.jobs.length ? n.jobs.map(function (j) {
      return "<li><strong>" + esc(j.agent) + "</strong> " + esc(j.task) + (j.title ? "<div class=\"af-feed-time\">" + esc(j.title) + "</div>" : "") +
        "<div class=\"af-feed-time\">i gang i " + esc(ago(j.since)) + "</div></li>";
    }).join("") : "<li class=\"af-feed-time\">Ingen arbejder lige nu.</li>";
    panel.innerHTML = "<button type=\"button\" class=\"af-close\" data-af-close aria-label=\"Luk\">\u00d7</button><h3>" + esc(n.title) + "</h3>" +
      "<p class=\"af-feed-time\">" + esc(n.sub) + (n.ai ? " \u00b7 bruger AI" : "") + "</p>" +
      "<dl class=\"af-dl\"><dt>Arbejder nu</dt><dd>" + n.run + "</dd><dt>Venter</dt><dd>" + n.wait + "</dd><dt>K\u00f8rsler i dag</dt><dd>" + n.done +
      (n.fail ? " (" + n.fail + " fejl)" : "") + "</dd><dt>Seneste</dt><dd>" + (n.last ? esc(ago(n.last)) + " siden" : "\u2013") + "</dd></dl>" +
      "<ul class=\"af-feed\">" + jobs + "</ul>" + aiControls(n) + "<p><a class=\"af-link\" href=\"" + esc(n.href) + "\">\u00c5bn " + esc(n.title) + " \u2192</a></p>";
    panel.hidden = false;
  }

  var admin = stage.getAttribute("data-admin") === "1";
  function aiControls(n) {
    if (!n.agent_ai || !n.agent_ai.length) { return ""; }
    return "<div class=\"af-ai-box\"><div class=\"af-feed-time\">K\u00f8rer som</div>" + n.agent_ai.map(function (a) {
      var seg = function (val, label, on) {
        return "<button type=\"submit\" name=\"use_ai\" value=\"" + val + "\" class=\"seg" + (on ? " seg-on" : "") + "\"" +
          (admin ? "" : " disabled") + ">" + label + "</button>";
      };
      return "<form method=\"post\" action=\"/settings/ai\" class=\"af-ai-row\"><input type=\"hidden\" name=\"csrf\" value=\"" + esc(csrf) +
        "\"><input type=\"hidden\" name=\"action\" value=\"agent\"><input type=\"hidden\" name=\"back\" value=\"/orchestration\">" +
        "<input type=\"hidden\" name=\"agent_id\" value=\"" + esc(a[0]) + "\"><span>" + esc(a[1]) + "</span><span class=\"seg-group\">" +
        seg("0", "Lokal", !a[2]) + seg("1", "AI", a[2]) + "</span></form>";
    }).join("") + "</div>";
  }
  function point(ev) {
    var r = svg.getBoundingClientRect();
    return { x: vb.x + (ev.clientX - r.left) / r.width * vb.w, y: vb.y + (ev.clientY - r.top) / r.height * vb.h };
  }
  function zoom(factor, cx, cy) {
    var nw = Math.max(300, Math.min(4000, vb.w * factor)), k = nw / vb.w;
    cx = cx === undefined ? vb.x + vb.w / 2 : cx; cy = cy === undefined ? vb.y + vb.h / 2 : cy;
    vb = { x: cx - (cx - vb.x) * k, y: cy - (cy - vb.y) * k, w: nw, h: vb.h * k };
    applyView();
  }
  stage.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var p = point(ev); zoom(ev.deltaY < 0 ? 0.85 : 1.18, p.x, p.y);
  }, { passive: false });
  stage.addEventListener("pointerdown", function (ev) {
    var node = ev.target.closest("[data-node]");
    moved = false;
    downNode = node ? node.getAttribute("data-node") : null;
    if (node && editable) {
      var n = byId()[node.getAttribute("data-node")], p = point(ev);
      dragging = { n: n, dx: p.x - n.x, dy: p.y - n.y };
    } else if (!node) {
      panning = { x: ev.clientX, y: ev.clientY, vb: { x: vb.x, y: vb.y, w: vb.w, h: vb.h } };
    }
    if (dragging || panning) { stage.setPointerCapture(ev.pointerId); }
  });
  stage.addEventListener("pointermove", function (ev) {
    if (dragging) {
      var p = point(ev);
      var nx = Math.round((p.x - dragging.dx) / 4) * 4, ny = Math.round((p.y - dragging.dy) / 4) * 4;
      if (Math.abs(nx - dragging.n.x) + Math.abs(ny - dragging.n.y) > 2) { moved = true; }
      dragging.n.x = nx; dragging.n.y = ny; draw();
    } else if (panning) {
      var r = svg.getBoundingClientRect();
      var dx = (ev.clientX - panning.x) / r.width * vb.w, dy = (ev.clientY - panning.y) / r.height * vb.h;
      if (Math.abs(dx) + Math.abs(dy) > 2) { moved = true; }
      vb = { x: panning.vb.x - dx, y: panning.vb.y - dy, w: vb.w, h: vb.h }; applyView();
    }
  });
  stage.addEventListener("pointerup", function (ev) {
    if (dragging && moved) { save(dragging.n); }
    else if (!moved && downNode) { selected = downNode; draw(); showPanel(); }
    dragging = null; panning = null; downNode = null;
  });
  stage.addEventListener("keydown", function (ev) {
    var node = ev.target.closest("[data-node]");
    if (node && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); selected = node.getAttribute("data-node"); draw(); showPanel(); }
  });
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-af]");
    if (ev.target.closest("[data-af-close]")) { selected = null; draw(); showPanel(); return; }
    if (!b) { return; }
    var what = b.getAttribute("data-af");
    if (what === "in") { zoom(0.8); } else if (what === "out") { zoom(1.25); }
    else if (what === "fit") { vb = bounds(); applyView(); }
    else if (what === "reset" && window.confirm("S\u00e6t alle bokse tilbage til standardplaceringen?")) {
      post({ reset: "1" }).then(function () { window.location.reload(); });
    }
  });
  function post(fields) {
    var body = new URLSearchParams(); body.append("csrf", csrf);
    Object.keys(fields).forEach(function (k) { body.append(k, fields[k]); });
    return fetch("/orchestration/layout", { method: "POST", body: body, credentials: "same-origin",
      headers: { "Content-Type": "application/x-www-form-urlencoded" } });
  }
  function save(n) { var pos = {}; pos[n.id] = [n.x, n.y]; post({ positions: JSON.stringify(pos) }); }

  function refresh() {
    if (document.hidden || dragging || panning) { return; }
    fetch("/orchestration/state", { credentials: "same-origin" }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (fresh) {
        if (!fresh) { return; }
        data = fresh;
        if (feed && fresh.feed) { feed.innerHTML = fresh.feed; }
        draw(); showPanel();
      }).catch(function () { /* keep the current view */ });
  }
  draw();
  setInterval(refresh, 10000);
})();

// Orkestrering: swimlanes. Drag a step horizontally to another column (or "Ny etape"); the order is saved at once.
(function () {
  "use strict";
  document.querySelectorAll("[data-wf-lanes]").forEach(function (lanes) {
    var form = lanes.parentNode.querySelector(".wf-lanes-form");
    if (!form) { return; }
    var dragged = null;
    lanes.addEventListener("dragstart", function (ev) {
      var step = ev.target.closest("[data-step]");
      if (!step) { return; }
      dragged = step; step.classList.add("wf-dragging");
      ev.dataTransfer.effectAllowed = "move";
      try { ev.dataTransfer.setData("text/plain", step.getAttribute("data-step")); } catch (e) { /* old browsers */ }
    });
    lanes.addEventListener("dragend", function () {
      if (dragged) { dragged.classList.remove("wf-dragging"); }
      lanes.querySelectorAll(".wf-over").forEach(function (c) { c.classList.remove("wf-over"); });
    });
    lanes.addEventListener("dragover", function (ev) {
      var col = ev.target.closest("[data-wf-stage]");
      if (!col || !dragged) { return; }
      ev.preventDefault();
      lanes.querySelectorAll(".wf-over").forEach(function (c) { if (c !== col) { c.classList.remove("wf-over"); } });
      col.classList.add("wf-over");
    });
    function save() {
      var result = [];
      lanes.querySelectorAll("[data-wf-stage]").forEach(function (c) {
        var steps = Array.prototype.map.call(c.querySelectorAll("[data-step]"), function (s) { return s.getAttribute("data-step"); });
        if (steps.length) { result.push(steps); }
      });
      form.querySelector("[name=lanes]").value = JSON.stringify(result);
      lanes.classList.add("wf-saving");
      form.submit();
    }
    function moveTo(step, col) {
      if (!step || !col || step.parentNode === col) { return false; }
      col.appendChild(step);
      save();
      return true;
    }
    // Click a step, then click the column it should go to (works without drag, also on touch screens).
    var picked = null;
    lanes.addEventListener("click", function (ev) {
      var step = ev.target.closest("[data-step]");
      var col = ev.target.closest("[data-wf-stage]");
      if (step && step !== picked) {
        if (picked) { picked.classList.remove("wf-picked"); }
        picked = step; step.classList.add("wf-picked"); lanes.classList.add("wf-picking");
        return;
      }
      if (picked && col && !moveTo(picked, col)) {
        picked.classList.remove("wf-picked"); picked = null; lanes.classList.remove("wf-picking");
      }
    });
    lanes.addEventListener("drop", function (ev) {
      var col = ev.target.closest("[data-wf-stage]");
      if (!col || !dragged) { return; }
      ev.preventDefault();
      moveTo(dragged, col);
    });
  });
})();
