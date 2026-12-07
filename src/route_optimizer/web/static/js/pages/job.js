// Short forms: REQ-18 = time budget, REQ-21 = cancel; the page polls GET /api/v1/jobs/{id} once a second.
// Optimisation progress (REQ-18) with cancel (REQ-21). Polls the job API.
(function () {
  "use strict";
  var box = document.getElementById("job");
  if (!box) { return; }
  var id = box.getAttribute("data-job");
  var limit = parseFloat(box.getAttribute("data-limit")) || 60;
  var bar = document.getElementById("bar");
  var phase = document.getElementById("phase");
  var elapsed = document.getElementById("elapsed");
  var best = document.getElementById("best");
  var msg = document.getElementById("msg");
  var cancelBtn = document.getElementById("cancel");

  function tick() {
    RO.api("GET", "/api/v1/jobs/" + id).then(function (r) {
      if (!r.ok) { msg.textContent = (r.data && r.data.detail) || "Could not read progress."; return; }
      var j = r.data;
      phase.textContent = j.phase;
      elapsed.textContent = j.elapsed_s.toFixed(0) + " s of " + limit.toFixed(0) + " s";
      if (j.best_distance_km != null) { best.textContent = j.best_distance_km.toFixed(1) + " km"; }
      bar.style.width = Math.min(100, (100 * j.elapsed_s) / limit) + "%";
      if (j.state === "done") {
        bar.style.width = "100%"; bar.parentNode.className = "progress done";  // green = success
        location.href = "/plan/review?date=" + j.day + "&done=" + id;
        return;
      }
      if (j.state === "failed" || j.state === "cancelled") {
        msg.textContent = j.message; msg.className = "flash " + (j.state === "failed" ? "error" : "warn");
        bar.parentNode.className = "progress " + (j.state === "failed" ? "failed" : "");  // red = failure
        cancelBtn.disabled = true;
        document.getElementById("again").hidden = false;
        return;
      }
      setTimeout(tick, 1000);
    }).catch(function () { setTimeout(tick, 2000); });
  }
  cancelBtn.addEventListener("click", function () {
    cancelBtn.disabled = true; phase.textContent = "cancelling";
    RO.api("POST", "/api/v1/jobs/" + id + "/cancel");
  });
  tick();
})();
