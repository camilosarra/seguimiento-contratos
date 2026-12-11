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
// Aviso inmediato si el porcentaje es menor que el del mes anterior.
document.addEventListener("input", function (e) {
  var el = e.target;
  if (!el.matches("[data-previo]") || el.getAttribute("data-previo") === "") return;
  var previo = parseFloat(el.getAttribute("data-previo"));
  var valor = parseFloat(String(el.value).replace(",", "."));
  var aviso = el.parentNode.querySelector(".aviso-retroceso");
  if (!aviso) {
    aviso = document.createElement("div");
    aviso.className = "msg aviso-retroceso";
    el.parentNode.appendChild(aviso);
  }
  aviso.textContent = (!isNaN(valor) && valor < previo - 1e-9)
    ? "El valor es menor que el del mes anterior (" + previo.toFixed(1).replace(".", ",") + " %). Solo regístrelo si aplica y justifíquelo en observaciones."
    : "";
});
