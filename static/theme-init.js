// Look: "disc" (new) or "classic" (original). Runs before first paint.
// The static site has only the new look.
(function () {
  var t = "disc";
  var isStatic = window.APP_CONFIG && window.APP_CONFIG.mode === "static";
  try { if (!isStatic) t = localStorage.getItem("theme") || "disc"; } catch (e) {}
  document.documentElement.dataset.theme = t === "classic" ? "classic" : "disc";
})();
