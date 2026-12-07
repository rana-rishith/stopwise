// Short forms: POD = proof of delivery, IndexedDB = browser database used as the offline outbox,
// SAF = safety requirement, REQ = functional requirement in the SRS (Software Requirements Specification),
// CSRF = cross-site request forgery token, 2xx/4xx/5xx = HTTP success / client error / server error.
//
// Driver screen: stop actions, proof of delivery and the offline outbox.
//
// REQ-32  arrived / delivered / failed, with time, user and device position
// REQ-34  updates made without signal are queued on the phone and sent in the
//         order recorded, without loss or duplication
// REQ-37  proof of delivery prompted after "delivered", can be skipped
// REQ-38  recipient name + signature drawn on screen
// REQ-39  up to three photos, compressed on the phone to 1 MB or less
// REQ-41  artefacts captured offline wait on the phone until upload succeeds
// SAF-2   each action is at most three taps (failed = 2 taps: "Could not deliver", then the reason)
//
// Outbox rules
//   * every item is tagged with the signed-in user's id; only that user's items are sent
//   * an item is removed only when the server accepted it (2xx; a replay of an
//     update already stored also answers 2xx with already_applied)
//   * 401, or 403 "form expired" (session ended)  -> pause, keep everything, ask to sign in
//   * other 4xx (refused: not your stop, route recalled, bad reason...) -> moved to a
//     "refused" list that stays visible until the driver dismisses it, never silently lost
//   * 5xx or no network -> pause and retry later, keeping the order
(function () {
  "use strict";
  var root = document.getElementById("driver-app");
  if (!root) { return; }
  var state = JSON.parse(root.getAttribute("data-state"));
  var USER = state.userId;
  var MAX_PHOTO = 1024 * 1024;

  // ---------------------------------------------------------------- IndexedDB outbox
  var DB_NAME = "route-optimizer", OUT = "outbox", BAD = "refused";
  function openDb() {
    return new Promise(function (res, rej) {
      var req = indexedDB.open(DB_NAME, 2);
      req.onupgradeneeded = function () {
        var db = req.result;
        if (!db.objectStoreNames.contains(OUT)) { db.createObjectStore(OUT, { keyPath: "seq", autoIncrement: true }); }
        if (!db.objectStoreNames.contains(BAD)) { db.createObjectStore(BAD, { keyPath: "seq" }); }
      };
      req.onsuccess = function () { res(req.result); };
      req.onerror = function () { rej(req.error); };
    });
  }
  function run(store, mode, fn) {
    return openDb().then(function (db) {
      return new Promise(function (res, rej) {
        var t = db.transaction(store, mode); var r = fn(t.objectStore(store));
        t.oncomplete = function () { res(r && r.result !== undefined ? r.result : r); };
        t.onerror = function () { rej(t.error); };
      });
    });
  }
  function all(store) {
    return openDb().then(function (db) {
      return new Promise(function (res) {
        var out = []; var c = db.transaction(store).objectStore(store).openCursor();
        c.onsuccess = function () { var cur = c.result; if (cur) { out.push(cur.value); cur.continue(); } else { res(out); } };
      });
    });
  }
  function mine(items) { return items.filter(function (i) { return i.user === USER; }); }
  function enqueue(item) {
    item.user = USER;
    item.recordedAt = item.recordedAt || new Date().toISOString();  // device time of the action (REQ-34)
    return run(OUT, "readwrite", function (s) { return s.add(item); }).then(refreshCounts);
  }
  function remove(seq) { return run(OUT, "readwrite", function (s) { return s.delete(seq); }); }
  function refuse(item, why) {
    item.why = why;
    return run(BAD, "readwrite", function (s) { return s.put(item); }).then(function () { return remove(item.seq); });
  }

  // ---------------------------------------------------------------- sending
  var flushing = false, paused = false;
  function send(item) {
    if (item.kind === "status") {
      var body = Object.assign({}, item.body, { recorded_at: item.recordedAt });
      return RO.api("POST", "/api/v1/stops/" + item.stopId + "/" + item.action, body);
    }
    var fd = new FormData();
    fd.append("recipient_name", item.recipient || "");
    fd.append("signature_data", item.signature || "");
    if (item.lat != null) { fd.append("latitude", item.lat); fd.append("longitude", item.lng); }
    fd.append("captured_at", item.recordedAt);  // also lets the server spot a replayed upload
    (item.photos || []).forEach(function (b, i) { fd.append("photos", b, "photo" + (i + 1) + ".jpg"); });
    return RO.api("POST", "/api/v1/stops/" + item.stopId + "/pod", fd);
  }
  function flush() {
    if (flushing || paused || !navigator.onLine) { return Promise.resolve(); }
    flushing = true;
    function next() {
      return all(OUT).then(mine).then(function (items) {
        if (!items.length) { return; }
        var item = items[0];  // oldest first: strict order
        return send(item).then(function (r) {
          var msg = (r.data && r.data.detail) || ("HTTP " + r.status);
          if (r.ok) { return remove(item.seq).then(next); }
          if (r.status === 401 || (r.status === 403 && /expired/i.test(msg))) {
            paused = true;
            note("Your session ended. Sign in again; " + items.length + " update(s) are kept on this phone.", "error");
            return;
          }
          if (r.status >= 400 && r.status < 500) {
            return refuse(item, msg).then(function () { note("Not accepted (stop " + item.stopId + "): " + msg, "error"); }).then(next);
          }
          // 5xx: try again later, keep the order
        }, function () { /* network error: keep everything */ });
      });
    }
    return next().catch(function () {}).then(function () { flushing = false; return refreshCounts(); });
  }

  // ---------------------------------------------------------------- UI helpers
  var net = document.getElementById("net");
  var queueEl = document.getElementById("queue");
  var notes = document.getElementById("notes");
  var refusedBox = document.getElementById("refused");
  function setNet() {
    net.textContent = navigator.onLine ? "Online" : "Offline: updates are saved on this phone";
    net.className = "netstate" + (navigator.onLine ? "" : " off");
  }
  function refreshCounts() {
    return Promise.all([all(OUT).then(mine), all(BAD).then(mine)]).then(function (r) {
      queueEl.textContent = r[0].length ? r[0].length + " update(s) waiting to send" : "";
      refusedBox.hidden = !r[1].length;
      var list = refusedBox.querySelector("ul"); list.innerHTML = "";
      r[1].forEach(function (i) {
        var li = document.createElement("li");
        li.textContent = "Stop " + i.stopId + " · " + (i.action || "proof of delivery") + ": " + i.why;
        list.appendChild(li);
      });
    }).catch(function () {});
  }
  document.getElementById("refused-clear").addEventListener("click", function () {
    all(BAD).then(mine).then(function (items) {
      return Promise.all(items.map(function (i) { return run(BAD, "readwrite", function (s) { return s.delete(i.seq); }); }));
    }).then(refreshCounts);
  });
  function note(text, kind) {
    var d = document.createElement("div"); d.className = "flash " + (kind || "ok"); d.textContent = text;
    notes.prepend(d); setTimeout(function () { d.remove(); }, 9000);
  }
  function position() {
    return new Promise(function (res) {
      if (!navigator.geolocation) { return res(null); }
      navigator.geolocation.getCurrentPosition(
        function (p) { res({ lat: p.coords.latitude, lng: p.coords.longitude }); },
        function () { res(null); }, { enableHighAccuracy: true, timeout: 4000, maximumAge: 60000 });
    });
  }

  function cards() { return Array.prototype.slice.call(document.querySelectorAll(".stop-card[data-stop]")); }
  function card(stopId) { return document.querySelector('.stop-card[data-stop="' + stopId + '"]'); }
  function showNext() {
    var open = cards().filter(function (c) { return c.getAttribute("data-open") === "1"; });
    cards().forEach(function (c) { c.hidden = true; });
    if (open.length) { open[0].hidden = false; } else { document.getElementById("all-done").hidden = false; }
    var rest = document.getElementById("later-count");
    if (rest) { rest.textContent = Math.max(0, open.length - 1); }
  }
  function markArrived(c) {
    c.querySelector("[data-arrived]").hidden = false;
    c.querySelector("[data-act=arrived]").disabled = true;
  }

  // Save the action on the phone first (never lost), update the screen at once,
  // then try to send in the background - the UI never waits for the network.
  function act(c, action, extra) {
    var stopId = c.getAttribute("data-stop");
    return position().then(function (pos) {
      var body = Object.assign({ latitude: pos ? pos.lat : null, longitude: pos ? pos.lng : null }, extra || {});
      return enqueue({ kind: "status", stopId: stopId, action: action, body: body });
    }).then(function () {
      if (action === "arrived") { markArrived(c); } else { c.setAttribute("data-open", "0"); }
      flush();
    });
  }

  // After a reload, apply outcomes still waiting in the outbox so a finished
  // stop is not shown again (and cannot be recorded twice).
  function applyQueued() {
    return all(OUT).then(mine).then(function (items) {
      items.forEach(function (i) {
        var c = card(i.stopId); if (!c || i.kind !== "status") { return; }
        if (i.action === "arrived") { markArrived(c); } else { c.setAttribute("data-open", "0"); }
      });
    }).catch(function () {});
  }

  // ---------------------------------------------------------------- proof of delivery
  var podPanel = document.getElementById("pod");
  var pad = document.getElementById("sigpad");
  var ctx = pad.getContext("2d");
  var drawing = false, inked = false, podStop = null;
  function sizePad() {
    // Setting width/height resets the canvas (and its scale), so the scale is never applied twice.
    var r = pad.getBoundingClientRect(); var dpr = window.devicePixelRatio || 1;
    pad.width = Math.max(1, Math.round(r.width * dpr)); pad.height = Math.max(1, Math.round(r.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineWidth = 2.2; ctx.lineCap = "round"; ctx.strokeStyle = "#111";
    inked = false;
  }
  function pt(e) { var r = pad.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
  pad.addEventListener("pointerdown", function (e) { drawing = true; inked = true; var p = pt(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); pad.setPointerCapture(e.pointerId); });
  pad.addEventListener("pointermove", function (e) { if (!drawing) { return; } var p = pt(e); ctx.lineTo(p.x, p.y); ctx.stroke(); });
  pad.addEventListener("pointerup", function () { drawing = false; });
  document.getElementById("sig-clear").addEventListener("click", sizePad);
  window.addEventListener("resize", function () { if (!podPanel.hidden) { sizePad(); } });  // rotation clears the pad

  // Re-encode a photo as JPEG of 1 MB or less (REQ-39). Bounded: at most 8 tries.
  function compress(file) {
    return new Promise(function (res, rej) {
      var img = new Image(); var url = URL.createObjectURL(file);
      img.onload = function () {
        var scale = Math.min(1, 1600 / Math.max(img.width, img.height, 1));
        var q = 0.82, tries = 0;
        (function attempt() {
          tries += 1;
          var c = document.createElement("canvas");
          c.width = Math.max(1, Math.round(img.width * scale)); c.height = Math.max(1, Math.round(img.height * scale));
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
          c.toBlob(function (b) {
            if (!b) { URL.revokeObjectURL(url); return rej(new Error("this photo could not be read")); }
            if (b.size <= MAX_PHOTO) { URL.revokeObjectURL(url); return res(b); }
            if (tries >= 8) { URL.revokeObjectURL(url); return rej(new Error("photo is still over 1 MB")); }
            if (q > 0.5) { q -= 0.12; } else { scale *= 0.7; }
            attempt();
          }, "image/jpeg", q);
        })();
      };
      img.onerror = function () { URL.revokeObjectURL(url); rej(new Error("not an image")); };
      img.src = url;
    });
  }

  function openPod(c) {
    podStop = c.getAttribute("data-stop");
    document.getElementById("pod-title").textContent = c.getAttribute("data-ref") + " · " + c.getAttribute("data-name");
    document.getElementById("pod-name").value = "";
    document.getElementById("pod-photos").value = "";
    cards().forEach(function (x) { x.hidden = true; });
    podPanel.hidden = false; sizePad();
    podPanel.scrollIntoView();
  }
  function closePod() { podPanel.hidden = true; podStop = null; showNext(); }

  document.getElementById("pod-skip").addEventListener("click", closePod);
  document.getElementById("pod-save").addEventListener("click", function () {
    var btn = this; btn.disabled = true;
    var files = Array.prototype.slice.call(document.getElementById("pod-photos").files || [], 0, 3);
    var name = document.getElementById("pod-name").value.trim().slice(0, 100);
    var sig = inked ? pad.toDataURL("image/png") : "";
    if (!name && !sig && !files.length) { btn.disabled = false; note("Add a name, signature or photo, or tap Skip.", "warn"); return; }
    Promise.all(files.map(compress)).then(function (photos) {
      return position().then(function (pos) {
        return enqueue({ kind: "pod", stopId: podStop, recipient: name, signature: sig, photos: photos,
                         lat: pos ? pos.lat : null, lng: pos ? pos.lng : null });
      });
    }).then(function () { note("Proof of delivery saved."); closePod(); flush(); })
      .catch(function (e) { note("Could not save: " + e.message, "error"); })
      .then(function () { btn.disabled = false; });
  });

  // ---------------------------------------------------------------- wire up
  root.addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]"); if (!b) { return; }
    var c = b.closest(".stop-card"); var a = b.getAttribute("data-act");
    if (a === "arrived") { act(c, "arrived"); }
    if (a === "delivered") { b.disabled = true; act(c, "delivered").then(function () { openPod(c); b.disabled = false; }); }
    if (a === "fail-open") { var f = c.querySelector("[data-fail]"); f.hidden = !f.hidden; }
    if (a === "failed") { act(c, "failed", { reason: b.getAttribute("data-reason") }).then(showNext); }
  });
  window.addEventListener("online", function () { paused = false; setNet(); flush(); });
  window.addEventListener("offline", setNet);
  setInterval(flush, 20000);
  setNet();
  applyQueued().then(function () { showNext(); refreshCounts(); flush(); });

  if ("serviceWorker" in navigator) { navigator.serviceWorker.register("/sw.js").catch(function () {}); }
})();
