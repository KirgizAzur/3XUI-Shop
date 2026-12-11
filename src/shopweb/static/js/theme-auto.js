/* Разрешает «Авто» в светлую или тёмную тему до отрисовки страницы. */
(function () {
  "use strict";
  var body = document.body;
  if (!body || body.dataset.theme !== "auto") return;
  var media = window.matchMedia("(prefers-color-scheme: light)");
  function apply() {
    body.dataset.theme = media.matches ? "light" : "dark";
  }
  apply();
  if (media.addEventListener) {
    media.addEventListener("change", apply);
  } else if (media.addListener) {
    media.addListener(apply);
  }
})();
