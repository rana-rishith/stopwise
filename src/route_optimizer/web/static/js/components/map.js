// Short forms: OSM = OpenStreetMap (map tiles, free, no key), REQ-22 = map/table sync, REQ-5 = place unresolved stops.
// Leaflet map of a plan: depot, numbered stops, one polyline per route.
// Tiles: standard OpenStreetMap tiles (free, no key). CARTO was dropped in
// Oct 2026 because its basemaps started returning "API KEY REQUIRED" tiles.
// Pin colours: route colour = still to do, green = delivered, red = failed,
// orange = driver has arrived (in progress). Depot = dark square "D".
// Map attribution is always shown (SRS OTH-7).
(function () {
  "use strict";
  var TILE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  var ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

  // Stop status -> pin class (green success, red failure, orange in progress).
  var STATUS_PIN = { DELIVERED: "ok", FAILED: "risk", ARRIVED: "prog" };

  function baseMap(el) {
    var map = L.map(el, { scrollWheelZoom: false, zoomControl: false });
    L.control.zoom({ position: "bottomright" }).addTo(map);  // where Google Maps puts it
    // OSM's tile policy blocks requests with no Referer. The page's own policy is
    // "same-origin" (sends none to other sites), so tiles get their own policy:
    // only the site origin (e.g. http://localhost:8000) is sent, never the path.
    L.tileLayer(TILE, { attribution: ATTR, maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin" }).addTo(map);
    map.on("focus", function () { map.scrollWheelZoom.enable(); });
    map.on("blur", function () { map.scrollWheelZoom.disable(); });
    return map;
  }

  function pin(label, colour, cls) {
    return L.divIcon({
      className: "",
      html: '<div class="pin ' + (cls || "") + '" style="border-color:' + colour + '">' + label + "</div>",
      iconSize: [26, 26], iconAnchor: [13, 13],
    });
  }

  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }

  function drawPlan(el) {
    var data = JSON.parse(el.getAttribute("data-plan"));
    var map = baseMap(el);
    var bounds = [];
    var layers = {};
    if (data.depot) {
      var d = [data.depot.lat, data.depot.lng];
      L.marker(d, { icon: pin("D", "#202124", "depot"), title: "Depot" }).addTo(map).bindPopup("<b>Depot</b><br>" + esc(data.depot.name));
      bounds.push(d);
    }
    data.routes.forEach(function (r) {
      var group = L.layerGroup().addTo(map);
      var line = data.depot ? [[data.depot.lat, data.depot.lng]] : [];
      r.stops.forEach(function (s) {
        var p = [s.lat, s.lng];
        line.push(p); bounds.push(p);
        var cls = STATUS_PIN[s.status] || "";
        L.marker(p, { icon: pin(s.seq, r.colour, cls), title: r.label + " stop " + s.seq + (cls ? " (" + s.status.toLowerCase() + ")" : "") })
          .addTo(group)
          .bindPopup("<b>" + esc(r.label) + " &middot; stop " + s.seq + "</b><br>" + esc(s.ref) + "<br>" + esc(s.name) + "<br>" + esc(s.status));
      });
      if (data.depot) { line.push([data.depot.lat, data.depot.lng]); }
      // White casing under a coloured line, like route lines in Google Maps.
      L.polyline(line, { color: "#ffffff", weight: 8, opacity: 0.9 }).addTo(group);
      L.polyline(line, { color: r.colour, weight: 5, opacity: 0.95 }).addTo(group)
        .bindTooltip(esc(r.label + " " + r.code), { sticky: true });
      layers[esc(r.label + " " + r.code)] = group;
    });
    (data.extra || []).forEach(function (x) {
      var p = [x.lat, x.lng]; bounds.push(p);
      L.circleMarker(p, { radius: 7, color: "#d93025", weight: 2, fillColor: "#d93025", fillOpacity: 0.25 }).addTo(map).bindPopup(esc(x.label));
    });
    if (Object.keys(layers).length > 1) { L.control.layers(null, layers, { collapsed: true }).addTo(map); }
    if (bounds.length) { map.fitBounds(bounds, { padding: [24, 24] }); } else { map.setView([26.9124, 75.7873], 11); }
    // Keep map and table in sync (REQ-22): clicking a row opens its marker.
    document.querySelectorAll("[data-focus-lat]").forEach(function (row) {
      row.addEventListener("click", function (e) {
        if (e.target.closest("form,button,a,select,input")) { return; }
        map.setView([parseFloat(row.getAttribute("data-focus-lat")), parseFloat(row.getAttribute("data-focus-lng"))], 15);
        el.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    });
    return map;
  }

  // REQ-5: place an unresolved stop on the map by clicking.
  function picker(el) {
    var map = baseMap(el);
    var latIn = document.getElementById(el.getAttribute("data-lat"));
    var lngIn = document.getElementById(el.getAttribute("data-lng"));
    var start = [parseFloat(el.getAttribute("data-center-lat")) || 26.9124, parseFloat(el.getAttribute("data-center-lng")) || 75.7873];
    map.setView(start, 12);
    var marker = null;
    el.classList.add("pick");
    function set(p) {
      latIn.value = p.lat.toFixed(6); lngIn.value = p.lng.toFixed(6);
      el.dispatchEvent(new CustomEvent("ro:pick", { detail: { lat: latIn.value, lng: lngIn.value } }));
    }
    map.on("click", function (e) {
      if (marker) { marker.setLatLng(e.latlng); }
      else {
        marker = L.marker(e.latlng, { draggable: true }).addTo(map);
        marker.on("dragend", function () { set(marker.getLatLng()); });
      }
      set(e.latlng);
    });
  }

  document.querySelectorAll(".map[data-plan]").forEach(drawPlan);
  document.querySelectorAll(".map[data-picker]").forEach(picker);
})();
