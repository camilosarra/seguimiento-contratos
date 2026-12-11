// Confirmación para acciones sensibles (sin scripts en línea por la política CSP).
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute("data-confirmar");
  if (msg && !window.confirm(msg)) { e.preventDefault(); }
});
// Evita doble envío de formularios.
document.addEventListener("submit", function (e) {
  if (e.defaultPrevented) return;
  var b = e.target.querySelector("button[type=submit]");
  if (b) { setTimeout(function () { b.disabled = true; }, 0); }
});
// Cambio de periodo en el dashboard.
document.addEventListener("change", function (e) {
  if (e.target.matches("[data-autoenvio]")) { e.target.form.submit(); }
});
