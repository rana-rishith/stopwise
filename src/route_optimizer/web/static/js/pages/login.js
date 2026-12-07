// Sign-in page: on a shared phone, forget the previous driver's cached route page.
// Shared phone: forget the previous driver's cached route page (customer names, phones).
if ("caches" in window) { caches.keys().then(function (ks) { ks.forEach(function (k) { if (k.indexOf("ro-driver") === 0) { caches.delete(k); } }); }); }
