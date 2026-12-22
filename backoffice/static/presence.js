// Caro's review time: while her review page is visible and she has used it in the last 3 minutes, tell the back office
// every 30 seconds. backoffice/metrics.py counts the distinct minutes; nothing else is sent.
(function () {
  var el = document.getElementById("rd-config") || document.getElementById("ws-config");
  if (!el) return;
  var cfg; try { cfg = JSON.parse(el.textContent); } catch (e) { return; }
  var slug = cfg.slug || (cfg.review ? cfg.store : "");
  if (!slug || !cfg.csrf || (el.id === "ws-config" && !cfg.expert)) return;
  var last = Date.now();
  ["mousemove", "keydown", "scroll", "click", "touchstart"].forEach(function (k) {
    window.addEventListener(k, function () { last = Date.now(); }, { passive: true });
  });
  function ping() {
    if (document.visibilityState !== "visible" || Date.now() - last > 180000) return;
    fetch("/api/review/" + encodeURIComponent(slug) + "/presence", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-GoChato-CSRF": cfg.csrf }, body: "{}" }).catch(function () {});
  }
  ping(); setInterval(ping, 30000);
})();
