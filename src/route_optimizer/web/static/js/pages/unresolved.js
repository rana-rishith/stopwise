// Addresses to fix (REQ-5): copy the clicked map point into the focused stop's form.
(function () {
  var target = null;
  RO.pickFor = function (input) { target = input.closest("form"); };
  document.getElementById("pickmap").addEventListener("ro:pick", function (e) {
    var f = target || document.querySelector("form[action$='/location']");
    if (f) { f.querySelector(".lat-in").value = e.detail.lat; f.querySelector(".lng-in").value = e.detail.lng; }
  });
})();
