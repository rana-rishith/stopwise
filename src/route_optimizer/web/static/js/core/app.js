// Short forms: CSRF = cross-site request forgery (token sent as X-CSRF-Token), PER-5 = board refresh requirement.
// Shared page behaviour: confirmation on destructive forms, CSRF helper.
(function () {
  "use strict";
  window.RO = window.RO || {};
  RO.csrf = function () {
    var m = document.querySelector('meta[name="csrf-token"]');
    return m ? m.getAttribute("content") : "";
  };
  RO.api = function (method, url, body) {
    var opts = { method: method, headers: { "X-CSRF-Token": RO.csrf(), "Accept": "application/json" }, credentials: "same-origin" };
    if (body instanceof FormData) { opts.body = body; }
    else if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) { return { ok: r.ok, status: r.status, data: data }; });
    });
  };
  document.addEventListener("submit", function (e) {
    var f = e.target;
    var msg = f.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) { e.preventDefault(); }
  });
  // Auto-refresh pages that ask for it (dispatch board, PER-5).
  var r = document.querySelector("[data-refresh]");
  if (r) {
    var secs = parseInt(r.getAttribute("data-refresh"), 10) || 10;
    var due = Date.now() + secs * 1000;
    setInterval(function () { if (!document.hidden && Date.now() >= due) { location.reload(); } }, 1000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden && Date.now() >= due) { location.reload(); } });
  }
})();
