(function () {
  "use strict";

  var status = document.querySelector("[data-tg-status]");
  var spinner = document.querySelector("[data-tg-spinner]");
  var fallback = document.querySelector("[data-tg-fallback]");

  function fail(message) {
    if (status) status.textContent = message;
    if (spinner) spinner.hidden = true;
    if (fallback) fallback.hidden = false;
  }

  var tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
    } catch (error) { /* старые клиенты Telegram */ }
  }
  var initData = tg && tg.initData ? tg.initData : "";
  if (!initData) {
    fail("Открой этот экран через Telegram-бот магазина.");
    return;
  }

  fetch("telegram-app/auth", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ init_data: initData }),
  })
    .then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok || !data.ok) {
          throw new Error(data.error || "Не удалось войти через Telegram");
        }
        return data;
      });
    })
    .then(function (data) {
      try {
        window.sessionStorage.setItem("shopweb-telegram-mini-app", "1");
      } catch (error) { /* приватный режим */ }
      window.location.replace(data.redirect || "/account/");
    })
    .catch(function (error) {
      fail(error.message || "Не удалось открыть кабинет. Попробуй ещё раз.");
    });
})();
