/* 3XUI Shop — клиентские улучшения (без зависимостей) */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function themeValue(name, fallback) {
    const value = getComputedStyle(document.body).getPropertyValue(name).trim();
    return value || fallback;
  }

  function onReady(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn);
    } else {
      fn();
    }
  }

  function showToast(message, type) {
    let stack = $("[data-toasts]");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("data-toasts", "");
      document.body.appendChild(stack);
    }
    const toast = document.createElement("div");
    toast.className = "toast toast-" + (type || "info");
    toast.setAttribute("role", "status");
    const icon = document.createElement("span");
    icon.className = "toast-icon";
    icon.innerHTML = type === "danger"
      ? '<svg class="icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>'
      : '<svg class="icon" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><polyline points="20 6 9 17 4 12"/></svg>';
    const text = document.createElement("span");
    text.textContent = message;
    toast.appendChild(icon);
    toast.appendChild(text);
    stack.appendChild(toast);
    setTimeout(() => hideToast(toast), 4200);
  }

  function hideToast(toast) {
    if (!toast || !toast.parentNode) return;
    toast.classList.add("is-hiding");
    setTimeout(() => toast.remove(), 260);
  }

  async function copyText(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* fall through */ }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch (e) {
      return false;
    }
  }

  function scrollToAnchor(target) {
    const header = $("#siteHeader");
    const offset = header ? header.offsetHeight + 12 : 0;
    const top = Math.max(0, window.scrollY + target.getBoundingClientRect().top - offset);
    window.scrollTo({ top, behavior: "smooth" });
  }

  function initAnchors() {
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest("a[href]");
      if (!link || link.target === "_blank" || link.hasAttribute("download")) return;
      const url = new URL(link.href, window.location.href);
      if (url.origin !== window.location.origin || url.pathname !== window.location.pathname || !url.hash) return;
      const target = document.getElementById(decodeURIComponent(url.hash.slice(1)));
      if (!target) return;
      event.preventDefault();
      scrollToAnchor(target);
      window.history.pushState(null, "", url.hash);
    });
    if (window.location.hash) {
      const target = document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
      if (target) setTimeout(() => scrollToAnchor(target), 30);
    }
  }

  function initHeader() {
    const header = $("#siteHeader");
    if (!header) return;
    const onScroll = () => header.classList.toggle("is-scrolled", window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });

    const toggle = $("[data-nav-toggle]");
    const nav = $("#mainNav");
    if (toggle && nav) {
      toggle.addEventListener("click", () => {
        const open = nav.classList.toggle("is-open");
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
      $$("a", nav).forEach((a) => a.addEventListener("click", () => {
        nav.classList.remove("is-open");
        toggle.setAttribute("aria-expanded", "false");
      }));
    }

    document.addEventListener("click", (event) => {
      $$(".user-menu[open]").forEach((menu) => {
        if (!menu.contains(event.target)) menu.removeAttribute("open");
      });
    });
  }

  function initAdminSidebar() {
    const sidebarToggle = $("[data-sidebar-toggle]");
    const sidebar = $("#adminSidebar");
    const backdrop = $("[data-sidebar-backdrop]");
    if (!sidebarToggle || !sidebar) return;
    if (sidebarToggle.dataset.sidebarInitialized === "1") return;
    sidebarToggle.dataset.sidebarInitialized = "1";
    const close = () => {
      sidebar.classList.remove("is-open");
      if (backdrop) backdrop.classList.remove("is-open");
    };
    sidebarToggle.addEventListener("click", () => {
      const open = sidebar.classList.toggle("is-open");
      if (backdrop) backdrop.classList.toggle("is-open", open);
    });
    if (backdrop) backdrop.addEventListener("click", close);
    $$(".admin-nav-link", sidebar).forEach((a) => a.addEventListener("click", close));
  }

  function initToasts() {
    $$(".toast").forEach((toast) => {
      const close = $("[data-toast-close]", toast);
      if (close) close.addEventListener("click", () => hideToast(toast));
      setTimeout(() => hideToast(toast), 6500);
    });
  }

  function initCopy() {
    $$("[data-copy-from], [data-copy-text]").forEach((button) => {
      if (button.dataset.copyBound === "1") return;
      button.dataset.copyBound = "1";
      button.addEventListener("click", async () => {
        const hasDirectText = button.hasAttribute("data-copy-text");
        let source = null;
        if (!hasDirectText) {
          if (button.dataset.copyFrom === "prev") {
            let node = button.previousElementSibling;
            while (node && !node.matches("input, textarea, [data-copy-value]")) node = node.previousElementSibling;
            source = node;
          } else {
            source = $(button.dataset.copyFrom);
          }
        }
        const text = hasDirectText
          ? (button.dataset.copyText || "")
          : (source ? (source.value || source.textContent || "") : (button.dataset.copy || ""));
        const ok = await copyText(text.trim());
        showToast(ok ? "Скопировано в буфер обмена" : "Не удалось скопировать — выделите текст вручную", ok ? "success" : "danger");
        if (ok) {
          if (button.hasAttribute("data-copy-flash") || button.hasAttribute("data-copy-icon-only")) {
            button.classList.add("is-copied");
            setTimeout(() => { button.classList.remove("is-copied"); }, 1400);
          } else {
            const original = button.innerHTML;
            button.innerHTML = "✓ Скопировано";
            setTimeout(() => { button.innerHTML = original; }, 1600);
          }
        }
      });
    });
  }

  function initSubscriptionLinkPrivacy() {
    $$("[data-sub-link-toggle]").forEach((button) => {
      if (button.dataset.subLinkBound === "1") return;
      button.dataset.subLinkBound = "1";
      const row = button.closest(".copy-row");
      const field = row && row.querySelector("[data-sub-link-field]");
      const input = row && row.querySelector("#subscription-link");
      if (!field || !input) return;
      const eye = button.querySelector('[data-sub-link-icon="eye"]');
      const eyeOff = button.querySelector('[data-sub-link-icon="eye-off"]');
      const sync = (revealed) => {
        field.classList.toggle("is-blurred", !revealed);
        button.classList.toggle("is-active", revealed);
        button.setAttribute("aria-pressed", revealed ? "true" : "false");
        const label = revealed ? "Скрыть ссылку" : "Показать ссылку";
        button.setAttribute("aria-label", label);
        button.setAttribute("title", label);
        if (eye) eye.hidden = revealed;
        if (eyeOff) eyeOff.hidden = !revealed;
      };
      sync(!field.classList.contains("is-blurred"));
      button.addEventListener("click", () => {
        const willReveal = field.classList.contains("is-blurred");
        sync(willReveal);
        if (willReveal) input.focus({ preventScroll: true });
        else input.blur();
      });
    });
  }

  function initPassword() {
    $$("[data-toggle-password]").forEach((button) => {
      button.addEventListener("click", () => {
        const wrap = button.closest(".input-icon");
        const input = wrap && $("input", wrap);
        if (!input) return;
        const isPassword = input.type === "password";
        input.type = isPassword ? "text" : "password";
        button.setAttribute("aria-label", isPassword ? "Скрыть пароль" : "Показать пароль");
      });
    });

    $$("[data-password-input][data-password-meter]").forEach((input) => {
      const meter = input.closest(".field") && $("[data-password-meter-bar]", input.closest(".field"));
      if (!meter) return;
      const score = () => {
        const value = input.value || "";
        let points = 0;
        if (value.length >= 8) points++;
        if (value.length >= 12) points++;
        if (/[A-ZА-Я]/.test(value) && /[a-zа-я]/.test(value)) points++;
        if (/\d/.test(value) || /[^A-Za-zА-Яа-я0-9]/.test(value)) points++;
        return Math.min(4, points);
      };
      const update = () => { meter.dataset.score = String(score()); };
      input.addEventListener("input", update);
      update();
    });
  }

  let formBusy = false;
  let busyOverlay = null;
  let busySafetyTimer = null;

  function ensureBusyOverlay() {
    if (busyOverlay) return busyOverlay;
    busyOverlay = document.createElement("div");
    busyOverlay.className = "form-busy-overlay";
    busyOverlay.setAttribute("data-form-busy-overlay", "");
    busyOverlay.setAttribute("role", "status");
    busyOverlay.setAttribute("aria-live", "assertive");
    busyOverlay.innerHTML = `
      <div class="form-busy-card">
        <span class="form-busy-spinner" aria-hidden="true"></span>
        <strong data-busy-title>Выполняем…</strong>
        <span>Подождите, не закрывайте страницу.</span>
      </div>`;
    document.body.appendChild(busyOverlay);
    return busyOverlay;
  }

  function markFormBusy(form) {
    if (formBusy) return;
    formBusy = true;
    const overlay = ensureBusyOverlay();
    const title = $("[data-busy-title]", overlay);
    if (title) {
      title.textContent = (form && form.dataset.busyText) || "Выполняем…";
    }
    overlay.classList.add("is-active");
    document.documentElement.classList.add("is-form-busy");
    if (form) {
      form.setAttribute("aria-busy", "true");
      $$('button:not([type="button"]), input[type="submit"]', form).forEach((button) => {
        if (!button.disabled) {
          button.disabled = true;
          button.dataset.busyDisabled = "1";
        }
      });
    }
    clearTimeout(busySafetyTimer);
    busySafetyTimer = setTimeout(() => {
      if (formBusy) resetFormBusy();
    }, 120000);
  }

  function resetFormBusy() {
    formBusy = false;
    clearTimeout(busySafetyTimer);
    busySafetyTimer = null;
    document.documentElement.classList.remove("is-form-busy");
    if (busyOverlay) busyOverlay.classList.remove("is-active");
    $$('[data-busy-disabled="1"]').forEach((button) => {
      button.disabled = false;
      delete button.dataset.busyDisabled;
    });
    $$("form[aria-busy]").forEach((form) => form.removeAttribute("aria-busy"));
  }

  function initSubmitBusy() {
    if (document.documentElement.dataset.submitBusyBound === "1") return;
    document.documentElement.dataset.submitBusyBound = "1";
    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if (event.defaultPrevented) return;
      if (formBusy) {
        event.preventDefault();
        return;
      }
      markFormBusy(form);
    });
    window.addEventListener("pageshow", () => {
      resetFormBusy();
    });
  }

  let confirmDialog = null;

  function ensureConfirmDialog() {
    if (confirmDialog) return confirmDialog;
    const dialog = document.createElement("dialog");
    dialog.className = "confirm-dialog";
    dialog.innerHTML = `
      <div class="confirm-dialog-card">
        <h3 data-confirm-title>Подтвердить действие?</h3>
        <p data-confirm-message></p>
        <div class="confirm-dialog-actions">
          <button class="btn btn-danger" type="button" data-confirm-ok>Подтвердить</button>
          <button class="btn btn-ghost" type="button" data-confirm-cancel>Отмена</button>
        </div>
      </div>`;
    document.body.appendChild(dialog);
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog && typeof dialog.close === "function") dialog.close();
    });
    confirmDialog = dialog;
    return dialog;
  }

  function initConfirm() {
    $$("form[data-confirm]").forEach((form) => {
      if (form.dataset.confirmBound === "1") return;
      form.dataset.confirmBound = "1";
      form.addEventListener("submit", (event) => {
        if (form.dataset.confirmed === "1") return;
        event.preventDefault();
        const message = form.dataset.confirm || "Продолжить?";
        const actionLabel = form.dataset.confirmAction || "Подтвердить";
        const dialog = ensureConfirmDialog();
        const ok = $("[data-confirm-ok]", dialog);
        const cancel = $("[data-confirm-cancel]", dialog);
        if (!ok || !cancel) return;
        const messageNode = $("[data-confirm-message]", dialog);
        if (messageNode) messageNode.textContent = message;
        ok.textContent = actionLabel;
        const close = () => {
          if (typeof dialog.close === "function") dialog.close();
        };
        const confirm = () => {
          close();
          form.dataset.confirmed = "1";
          markFormBusy(form);
          form.submit();
        };
        ok.onclick = confirm;
        cancel.onclick = close;
        if (typeof dialog.showModal === "function") {
          dialog.showModal();
        } else if (window.confirm(message)) {
          confirm();
        }
      });
    });
  }

  function initFileImports() {
    $$(".backup-import input[type='file']").forEach((input) => {
      input.addEventListener("change", () => {
        if (!input.files || !input.files.length) return;
        const form = input.closest("form");
        if (form) form.requestSubmit();
      });
    });
  }

  let yookassaWidgetPromise = null;

  function loadYooKassaWidget() {
    if (window.YooMoneyCheckoutWidget) return Promise.resolve();
    if (yookassaWidgetPromise) return yookassaWidgetPromise;
    yookassaWidgetPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://yookassa.ru/checkout-widget/v1/checkout-widget.js";
      script.async = true;
      script.onload = resolve;
      script.onerror = () => reject(new Error("Не удалось загрузить форму ЮKassa"));
      document.head.appendChild(script);
    });
    return yookassaWidgetPromise;
  }

  function initYooKassaWidgets() {
    const holders = $$("[data-yookassa-widget]");
    if (!holders.length) return;
    loadYooKassaWidget().then(() => {
      holders.forEach((holder) => {
        if (!holder.dataset.confirmationToken || holder.dataset.initialized) return;
        holder.dataset.initialized = "1";
        try {
          const checkout = new window.YooMoneyCheckoutWidget({
            confirmation_token: holder.dataset.confirmationToken,
            return_url: holder.dataset.returnUrl,
            customization: {
              colors: {
                control_primary: themeValue("--accent", "#5b8cff"),
                control_primary_content: "#ffffff",
                background: themeValue("--surface-solid", "#0d1424"),
                text: themeValue("--text", "#e8eefc"),
                border: "#243453",
              },
            },
            error_callback: (error) => {
              holder.innerHTML = '<div class="callout callout-warning">Не удалось открыть форму оплаты. Обновите страницу или выберите оплату по QR-коду.</div>';
              console.error(error);
            },
          });
          checkout.render(holder.id).catch((error) => {
            holder.innerHTML = '<div class="callout callout-warning">Не удалось открыть форму оплаты. Обновите страницу.</div>';
            console.error(error);
          });
        } catch (error) {
          holder.innerHTML = '<div class="callout callout-warning">Не удалось открыть форму оплаты. Обновите страницу.</div>';
          console.error(error);
        }
      });
    }).catch(() => {
      holders.forEach((holder) => {
        holder.innerHTML = '<div class="callout callout-warning">Форма оплаты не загрузилась. Проверьте интернет и обновите страницу.</div>';
      });
    });
  }

  function initHostFilter() {
    const filter = $("[data-host-filter]");
    if (!filter) return;
    const groups = $$("[data-host-group]");
    const buttons = $$("[data-host-target]", filter);
    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        const target = button.dataset.hostTarget;
        buttons.forEach((item) => item.classList.toggle("is-active", item === button));
        groups.forEach((group) => {
          group.hidden = target !== "all" && group.dataset.hostGroup !== target;
        });
      });
    });
  }

  function initAmountPresets() {
    $$("[data-topup-amount]").forEach((button) => {
      button.addEventListener("click", () => {
        const form = button.closest("form");
        const input = form && $("[data-topup-input]", form);
        if (!input) return;
        input.value = button.dataset.topupAmount;
        $$(".amount-chip", form).forEach((chip) => chip.classList.toggle("is-active", chip === button));
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
  }

  function initHostTests() {
    $$("[data-test-host]").forEach((button) => {
      button.addEventListener("click", async () => {
        const url = button.dataset.testUrl;
        const target = document.getElementById(button.dataset.testTarget);
        if (!url || !target) return;
        const original = button.innerHTML;
        button.disabled = true;
        button.textContent = "Проверяем…";
        target.innerHTML = '<div class="test-ok">Подключаемся к панели…</div>';
        try {
          const response = await fetch(url, { headers: { Accept: "application/json" } });
          const data = await response.json();
          if (data.ok) {
            const items = (data.inbounds || []).map((item) =>
              `<li>#${item.id} · ${escapeHtml(item.remark || "без названия")} · ${escapeHtml(item.protocol || "")} · порт ${item.port}${item.enable ? "" : " · выключен"}</li>`
            ).join("");
            const missing = (data.missing_inbounds || []).length
              ? `<div class="test-err" style="margin-top:8px">Не найдены inbound'ы: ${data.missing_inbounds.join(", ")}</div>`
              : "";
            target.innerHTML = `<div class="test-ok"><strong>Подключение успешно</strong><ul>${items || "<li>Нет inbound'ов</li>"}</ul>${missing}</div>`;
          } else {
            target.innerHTML = `<div class="test-err"><strong>Ошибка подключения</strong><br>${escapeHtml(data.error || "Неизвестная ошибка")}</div>`;
          }
        } catch (error) {
          target.innerHTML = `<div class="test-err"><strong>Ошибка сети</strong><br>${escapeHtml(String(error))}</div>`;
        } finally {
          button.disabled = false;
          button.innerHTML = original;
        }
      });
    });
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  let orderPollTimer = null;

  function initOrderPoll() {
    if (orderPollTimer) {
      clearInterval(orderPollTimer);
      orderPollTimer = null;
    }
    const holder = $("[data-order-poll]");
    if (!holder) return;
    const url = holder.dataset.statusUrl;
    if (!url) return;
    const pollInterval = Math.max(1000, Number(holder.dataset.pollInterval) || 5000);
    let attempts = 0;
    orderPollTimer = setInterval(async () => {
      attempts++;
      if (attempts > 120 || document.hidden) {
        if (attempts > 120) {
          clearInterval(orderPollTimer);
          orderPollTimer = null;
        }
        return;
      }
      try {
        const response = await fetch(url, { headers: { Accept: "application/json" } });
        if (!response.ok) return;
        const data = await response.json();
        if (data.completed) {
          clearInterval(orderPollTimer);
          orderPollTimer = null;
          showToast("Оплата получена! Подписка выдана.", "success");
          setTimeout(() => window.location.reload(), 700);
        } else if (data.status === "cancelled") {
          clearInterval(orderPollTimer);
          orderPollTimer = null;
          showToast(data.error || "Время оплаты истекло. Создайте новый заказ.", "warning");
          setTimeout(() => window.location.reload(), 900);
        } else if (data.status === "failed") {
          clearInterval(orderPollTimer);
          orderPollTimer = null;
          showToast(data.error || "Не удалось выдать подписку. Мы уже разбираемся.", "danger");
          setTimeout(() => window.location.reload(), 900);
        }
      } catch (e) { /* игнорируем сетевые ошибки */ }
    }, pollInterval);
  }

  function initKeyActions() {
    $$("details.key-edit-actions").forEach((details) => {
      if (details.dataset.keyActionsBound === "1") return;
      details.dataset.keyActionsBound = "1";
      const summary = details.querySelector("summary");
      const pop = details.querySelector(".row-actions-pop");
      if (!summary || !pop) return;
      const place = () => {
        const rect = summary.getBoundingClientRect();
        const width = pop.offsetWidth || 250;
        const left = Math.max(8, Math.min(window.innerWidth - width - 8, rect.right - width));
        pop.style.left = Math.round(left) + "px";
        pop.style.top = Math.round(rect.bottom + 6) + "px";
        const height = pop.offsetHeight || 220;
        if (rect.bottom + 6 + height > window.innerHeight - 8 && rect.top - height - 6 > 8) {
          pop.style.top = Math.round(rect.top - height - 6) + "px";
        }
      };
      details.addEventListener("toggle", () => {
        if (!details.open) {
          pop.classList.remove("is-floating");
          return;
        }
        pop.classList.add("is-floating");
        place();
        requestAnimationFrame(place);
      });
      document.addEventListener("click", (event) => {
        if (details.open && !details.contains(event.target)) {
          details.open = false;
        }
      });
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && details.open) {
          details.open = false;
          summary.focus();
        }
      });
      window.addEventListener("resize", () => {
        if (details.open) place();
      });
      window.addEventListener("scroll", () => {
        if (details.open) place();
      }, true);
    });
  }

  function initSubscriptionQr() {
    $$("[data-qr-toggle]").forEach((button) => {
      if (button.dataset.qrToggleBound === "1") return;
      button.dataset.qrToggleBound = "1";
      const panel = document.getElementById(button.getAttribute("aria-controls") || "");
      if (!panel) return;
      const setOpen = (open) => {
        panel.classList.toggle("is-open", open);
        panel.setAttribute("aria-hidden", open ? "false" : "true");
        if (open) panel.removeAttribute("inert");
        else panel.setAttribute("inert", "");
        button.classList.toggle("is-active", open);
        button.setAttribute("aria-expanded", open ? "true" : "false");
        const label = open ? "Скрыть QR-код" : "Показать QR-код";
        button.setAttribute("aria-label", label);
        button.setAttribute("title", label);
      };
      setOpen(panel.classList.contains("is-open"));
      button.addEventListener("click", () => {
        setOpen(!panel.classList.contains("is-open"));
      });
    });
  }

  function autoSizeConfigTextareas(root) {
    $$(".ext-config-text", root || document).forEach((area) => {
      if (!area.offsetWidth) return;
      area.style.height = "auto";
      const styles = getComputedStyle(area);
      const lineHeight = parseFloat(styles.lineHeight) || 16.5;
      const spare = Math.ceil(lineHeight) + 2;
      const needed = Math.max(area.scrollHeight, lineHeight) + spare;
      area.style.height = Math.ceil(needed) + "px";
      if (area.scrollHeight > area.clientHeight) {
        area.style.height = Math.ceil(area.scrollHeight + spare) + "px";
      }
    });
  }

  function bindConfigTextareaResize() {
    if (window.__extConfigResizeBound) return;
    window.__extConfigResizeBound = true;
    let timer = null;
    window.addEventListener("resize", () => {
      clearTimeout(timer);
      timer = setTimeout(() => autoSizeConfigTextareas(), 120);
    });
  }

  function initExtendedProtocols() {
    $$("[data-extended]").forEach((root) => {
      if (root.dataset.extendedBound === "1") return;
      root.dataset.extendedBound = "1";
      const activateCountry = (countryKey) => {
        $$("[data-ext-country]", root).forEach((button) => {
          const active = button.dataset.extCountry === countryKey;
          button.classList.toggle("is-active", active);
          button.setAttribute("aria-pressed", active ? "true" : "false");
        });
        $$("[data-ext-country-panel]", root).forEach((panel) => {
          panel.classList.toggle("is-active", panel.dataset.extCountryPanel === countryKey);
        });
        autoSizeConfigTextareas(root);
      };
      $$("[data-ext-country]", root).forEach((button) => {
        button.addEventListener("click", () => activateCountry(button.dataset.extCountry || ""));
      });
      $$("[data-ext-protocol]", root).forEach((button) => {
        button.addEventListener("click", () => {
          const scope = button.closest("[data-ext-country-panel]");
          if (!scope) return;
          const protocolKey = button.dataset.extProtocol || "";
          $$("[data-ext-protocol]", scope).forEach((item) => {
            const active = item === button;
            item.classList.toggle("is-active", active);
            item.setAttribute("aria-pressed", active ? "true" : "false");
          });
          $$("[data-ext-panel]", scope).forEach((item) => {
            item.classList.toggle("is-active", item.dataset.extPanel === protocolKey);
          });
          autoSizeConfigTextareas(scope);
        });
      });
      $$("[data-ext-reveal]", root).forEach((button) => {
        if (button.dataset.extRevealBound === "1") return;
        button.dataset.extRevealBound = "1";
        button.addEventListener("click", () => {
          const wrap = button.closest(".ext-val-secret");
          if (!wrap) return;
          const mask = wrap.querySelector(".ext-secret-mask");
          const value = wrap.querySelector(".ext-secret-value");
          if (!mask || !value) return;
          const show = value.hasAttribute("hidden");
          if (show) {
            value.removeAttribute("hidden");
            mask.setAttribute("hidden", "");
          } else {
            value.setAttribute("hidden", "");
            mask.removeAttribute("hidden");
          }
          const label = show ? "Скрыть ключ" : "Показать ключ";
          button.setAttribute("aria-label", label);
          button.setAttribute("title", label);
        });
      });
      $$("[data-ext-download]", root).forEach((button) => {
        if (button.dataset.extDownloadBound === "1") return;
        button.dataset.extDownloadBound = "1";
        button.addEventListener("click", () => {
          const wrap = button.closest(".ext-config");
          const area = wrap && wrap.querySelector(".ext-config-text");
          if (!area) return;
          const blob = new Blob([area.value || ""], { type: "text/plain;charset=utf-8" });
          const url = URL.createObjectURL(blob);
          const link = document.createElement("a");
          link.href = url;
          link.download = button.dataset.extDownload || "config.conf";
          document.body.appendChild(link);
          link.click();
          link.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1500);
        });
      });
      autoSizeConfigTextareas(root);
      bindConfigTextareaResize();
    });
  }

  function initSubscriptionSections() {
    $$("[data-sub-section]").forEach((section) => {
      if (section.dataset.subSectionBound === "1") return;
      section.dataset.subSectionBound = "1";
      const toggle = $("[data-section-toggle]", section);
      const body = $("[data-section-body]", section);
      if (!toggle || !body) return;
      const setOpen = (open) => {
        section.classList.toggle("is-open", open);
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
        body.setAttribute("aria-hidden", open ? "false" : "true");
        if (open) {
          body.removeAttribute("inert");
          autoSizeConfigTextareas(section);
          requestAnimationFrame(() => autoSizeConfigTextareas(section));
        } else {
          body.setAttribute("inert", "");
        }
      };
      setOpen(section.classList.contains("is-open"));
      toggle.addEventListener("click", () => {
        setOpen(!section.classList.contains("is-open"));
      });
    });
  }

  function initPlanOptions() {
    $$("[data-plan-card]").forEach((card) => {
      if (card.dataset.planOptionsBound === "1") return;
      card.dataset.planOptionsBound = "1";
      const buttons = $$("[data-plan-duration-option]", card);
      if (!buttons.length) return;
      const priceEl = $("[data-plan-price]", card);
      const oldEl = $("[data-plan-old]", card);
      const periodEl = $("[data-plan-period]", card);
      const perDayEl = $("[data-plan-per-day]", card);
      const saveEl = $("[data-plan-save]", card);
      const cta = $("[data-plan-cta]", card);
      buttons.forEach((button) => {
        button.addEventListener("click", () => {
          buttons.forEach((other) => {
            const active = other === button;
            other.classList.toggle("is-active", active);
            other.setAttribute("aria-pressed", active ? "true" : "false");
          });
          if (priceEl) priceEl.textContent = button.dataset.priceLabel || "";
          if (oldEl) {
            const showOld = button.dataset.oldActive === "1";
            oldEl.hidden = !showOld;
            oldEl.textContent = showOld ? button.dataset.oldLabel || "" : "";
          }
          if (periodEl) {
            periodEl.textContent = button.dataset.durationLabel
              ? "за " + button.dataset.durationLabel
              : "";
          }
          if (perDayEl) perDayEl.textContent = button.dataset.perDayLabel || "";
          if (saveEl) {
            const discount = Number(button.dataset.discount || 0);
            saveEl.hidden = !discount;
            saveEl.textContent = discount ? "−" + discount + "%" : "";
          }
          if (cta && button.dataset.checkoutUrl) cta.href = button.dataset.checkoutUrl;
        });
      });
    });
  }

  function initPlanOptionRows() {
    const maxOptions = 4;
    const syncAdd = (rows, addBtn) => {
      if (!rows || !addBtn) return;
      const count = rows.querySelectorAll(".plan-option-row").length;
      const limit = Number(rows.dataset.maxOptions || maxOptions);
      const full = count >= limit;
      addBtn.disabled = full;
      addBtn.classList.toggle("is-full", full);
      addBtn.title = full ? "Можно добавить не более " + limit + " сроков" : "";
    };
    $$("[data-plan-option-rows]").forEach((rows) => {
      if (rows.dataset.planOptionRowsBound === "1") return;
      rows.dataset.planOptionRowsBound = "1";
      const form = rows.closest("form");
      const addBtn = form ? $("[data-plan-option-add]", form) : null;
      syncAdd(rows, addBtn);
      rows.addEventListener("click", (event) => {
        const remove = event.target.closest("[data-plan-option-remove]");
        if (!remove) return;
        if (rows.querySelectorAll(".plan-option-row").length <= 1) return;
        const row = remove.closest(".plan-option-row");
        if (row) row.remove();
        syncAdd(rows, addBtn);
      });
    });
    $$("[data-plan-option-add]").forEach((button) => {
      if (button.dataset.planOptionAddBound === "1") return;
      button.dataset.planOptionAddBound = "1";
      button.addEventListener("click", () => {
        const form = button.closest("form");
        const rows = form ? form.querySelector("[data-plan-option-rows]") : null;
        const template = document.getElementById("plan-option-template");
        if (!rows || !template) return;
        const limit = Number(rows.dataset.maxOptions || maxOptions);
        if (rows.querySelectorAll(".plan-option-row").length >= limit) {
          syncAdd(rows, button);
          return;
        }
        const row = template.content.firstElementChild.cloneNode(true);
        rows.appendChild(row);
        syncAdd(rows, button);
        const input = row.querySelector("input");
        if (input) input.focus();
      });
    });
  }

  function initVerifyPoll() {
    const holder = $("[data-verify-poll]");
    if (!holder || holder.dataset.verifyPollBound === "1") return;
    holder.dataset.verifyPollBound = "1";
    const url = holder.dataset.statusUrl;
    const fallbackRedirect = holder.dataset.redirectUrl || "/account/";
    if (!url) return;
    try {
      localStorage.removeItem("shopweb-email-verified");
      localStorage.removeItem("shopweb-email-verified-ack");
    } catch (e) { /* приватный режим */ }
    let attempts = 0;
    let stopped = false;
    let checking = false;
    let timer = null;
    let safety = null;
    const stop = () => {
      stopped = true;
      if (timer) clearInterval(timer);
      if (safety) clearTimeout(safety);
    };
    const check = async () => {
      if (stopped || checking || document.hidden) return;
      checking = true;
      try {
        const response = await fetch(url, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          cache: "no-store",
        });
        if (response.ok) {
          const data = await response.json();
          if (data.verified) {
            stop();
            let signal = "";
            try {
              signal = localStorage.getItem("shopweb-email-verified") || "";
            } catch (e) { /* приватный режим */ }
            if (signal) {
              try {
                localStorage.setItem("shopweb-email-verified-ack", signal);
              } catch (e) { /* приватный режим */ }
            }
            const next = data.redirect || fallbackRedirect;
            if (signal) {
              window.location.href = next;
            } else {
              // Даём странице из письма время сообщить о себе и закрыться.
              setTimeout(() => { window.location.href = next; }, 700);
            }
          }
        }
      } catch (e) { /* игнорируем сетевые ошибки */ }
      finally { checking = false; }
    };
    timer = setInterval(() => {
      attempts++;
      if (attempts > 300) {
        stop();
        return;
      }
      check();
    }, 2500);
    safety = setTimeout(stop, 15 * 60 * 1000);
    const onVisible = () => { if (!document.hidden) check(); };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    window.addEventListener("storage", (event) => {
      if (event.key === "shopweb-email-verified") {
        try {
          localStorage.setItem(
            "shopweb-email-verified-ack", event.newValue || String(Date.now())
          );
        } catch (e) { /* приватный режим */ }
        stop();
        window.location.href = fallbackRedirect;
      }
    });
    check();
  }

  function initEmailVerifiedSignal() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("email_verified") !== "1") return;
    try {
      localStorage.setItem("shopweb-email-verified", String(Date.now()));
    } catch (e) { /* приватный режим */ }
    params.delete("email_verified");
    const query = params.toString();
    window.history.replaceState(
      null,
      "",
      window.location.pathname + (query ? "?" + query : "") + window.location.hash
    );
  }

  function initVerifyDone() {
    const holder = $("[data-verify-done]");
    if (!holder || holder.dataset.verifyDoneBound === "1") return;
    holder.dataset.verifyDoneBound = "1";
    const signal = holder.dataset.signal || String(Date.now());
    const nextUrl = holder.dataset.nextUrl || "/account/";
    const ackKey = "shopweb-email-verified-ack";
    let acked = false;
    try {
      localStorage.setItem("shopweb-email-verified", signal);
    } catch (e) { /* приватный режим */ }
    const readAck = () => {
      try { return localStorage.getItem(ackKey) === signal; } catch (e) { return false; }
    };
    window.addEventListener("storage", (event) => {
      if (event.key === ackKey && event.newValue === signal) acked = true;
    });
    setTimeout(() => {
      if (acked || readAck()) {
        // Вкладка регистрации уже получила сигнал и входит в аккаунт.
        try { window.close(); } catch (e) { /* браузер может запретить */ }
        setTimeout(() => { window.location.href = nextUrl; }, 350);
      } else {
        // Рядом нет вкладки регистрации — остаёмся здесь и открываем аккаунт.
        window.location.href = nextUrl;
      }
    }, 800);
  }

  function drawChart(canvas) {
    let series = [];
    try { series = JSON.parse(canvas.dataset.series || "[]"); } catch (e) { return; }
    if (!series.length) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width) return;
    const dpr = window.devicePixelRatio || 1;
    const height = rect.height || 220;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, height);

    const pad = { top: 14, right: 8, bottom: 24, left: 8 };
    const width = rect.width - pad.left - pad.right;
    const h = height - pad.top - pad.bottom;
    const max = Math.max.apply(null, series.map((d) => Number(d.amount) || 0).concat([1]));
    const count = series.length;

    ctx.strokeStyle = "rgba(148,163,184,.12)";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 3; i++) {
      const y = pad.top + (h * i) / 3;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + width, y);
      ctx.stroke();
    }

    const gap = Math.max(2, width / count * 0.28);
    const barWidth = Math.max(2, (width - gap * (count - 1)) / count);
    const gradient = ctx.createLinearGradient(0, pad.top, 0, pad.top + h);
    const accentRgb = themeValue("--accent-rgb", "91, 140, 255");
    gradient.addColorStop(0, `rgba(${accentRgb}, .85)`);
    gradient.addColorStop(1, `rgba(${accentRgb}, .12)`);

    const points = [];
    series.forEach((item, index) => {
      const value = Number(item.amount) || 0;
      const barHeight = max > 0 ? (value / max) * h : 0;
      const x = pad.left + index * (barWidth + gap);
      const y = pad.top + h - barHeight;
      ctx.fillStyle = gradient;
      const radius = Math.min(4, barWidth / 2);
      ctx.beginPath();
      ctx.moveTo(x, pad.top + h);
      ctx.lineTo(x, y + radius);
      ctx.quadraticCurveTo(x, y, x + radius, y);
      ctx.lineTo(x + barWidth - radius, y);
      ctx.quadraticCurveTo(x + barWidth, y, x + barWidth, y + radius);
      ctx.lineTo(x + barWidth, pad.top + h);
      ctx.closePath();
      ctx.fill();
      points.push([x + barWidth / 2, y]);
    });

    ctx.strokeStyle = "rgba(45,212,191,.75)";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    points.forEach(([x, y], index) => {
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    const labelEvery = Math.max(1, Math.ceil(count / 6));
    ctx.fillStyle = "rgba(139,154,181,.8)";
    ctx.font = '10px "Segoe UI", sans-serif';
    ctx.textAlign = "center";
    series.forEach((item, index) => {
      if (index % labelEvery !== 0 && index !== count - 1) return;
      const x = pad.left + index * (barWidth + gap) + barWidth / 2;
      const label = String(item.day || "").slice(5);
      ctx.fillText(label, x, height - 7);
    });
  }

  function initCharts() {
    const canvases = $$("canvas[data-chart]");
    if (!canvases.length) return;
    const drawAll = () => canvases.forEach(drawChart);
    drawAll();
    let timer = null;
    window.addEventListener("resize", () => {
      clearTimeout(timer);
      timer = setTimeout(drawAll, 160);
    });
  }

  function initScripts(root) {
    $$("script[src]", root).forEach((old) => {
      const script = document.createElement("script");
      Array.from(old.attributes).forEach((attr) => script.setAttribute(attr.name, attr.value));
      old.replaceWith(script);
    });
  }

  function initTables() {
    $$(".data-table").forEach((table) => {
      const headers = $$("thead th", table).map((cell) => (cell.textContent || "").trim());
      $$("tbody tr", table).forEach((row) => {
        Array.from(row.children).forEach((cell, index) => {
          if (!cell.hasAttribute("data-label")) {
            cell.setAttribute("data-label", headers[index] || "");
          }
        });
      });
    });
  }

  function initReveal() {
    if (!("IntersectionObserver" in window)) return;
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.08 });
    $$(".reveal").forEach((el) => observer.observe(el));
  }

  function initLogoPicker() {
    $$("[data-logo-picker]").forEach((picker) => {
      const input = $("[data-logo-input]", picker);
      const preview = $("[data-logo-preview]", picker);
      const fallback = $("[data-logo-default]", picker);
      const label = $("[data-logo-label]", picker);
      const removeButton = $("[data-logo-remove]", picker);
      const removeInput = $("[data-logo-remove-input]", picker);
      if (!input || !preview || !label || !removeButton || !removeInput) return;
      const originalSrc = preview.getAttribute("src") || "";
      const defaultLabel = picker.dataset.defaultLabel || "Стандартная картинка сайта";
      const selectedLabel = picker.dataset.selectedLabel || "Иконка";
      let objectUrl = "";
      let pending = false;

      function clearObjectUrl() {
        if (objectUrl) {
          URL.revokeObjectURL(objectUrl);
          objectUrl = "";
        }
      }

      function showDefault() {
        clearObjectUrl();
        pending = false;
        preview.hidden = true;
        preview.removeAttribute("src");
        if (fallback) fallback.hidden = false;
        label.textContent = defaultLabel;
        removeButton.hidden = true;
        removeInput.value = "";
        input.value = "";
      }

      function showImage(src, isPending) {
        pending = isPending;
        preview.src = src;
        preview.hidden = false;
        if (fallback) fallback.hidden = true;
        label.textContent = selectedLabel;
        removeButton.hidden = false;
      }

      function showStored() {
        clearObjectUrl();
        pending = false;
        removeInput.value = "";
        input.value = "";
        if (originalSrc) {
          showImage(originalSrc, false);
        } else {
          showDefault();
        }
      }

      input.addEventListener("change", () => {
        const file = input.files && input.files[0];
        if (!file) return;
        clearObjectUrl();
        objectUrl = URL.createObjectURL(file);
        removeInput.value = "";
        showImage(objectUrl, true);
      });

      removeButton.addEventListener("click", () => {
        if (pending) {
          showStored();
          return;
        }
        if (picker.dataset.hasLogo === "1") {
          clearObjectUrl();
          pending = false;
          preview.hidden = true;
          preview.removeAttribute("src");
          if (fallback) fallback.hidden = false;
          label.textContent = defaultLabel;
          removeButton.hidden = true;
          removeInput.value = "1";
          input.value = "";
        } else {
          showDefault();
        }
      });
    });
  }

  function initAccountDelete() {
    const form = $("[data-account-delete-form]");
    const dialog = $("[data-account-delete-dialog]");
    if (!form || !dialog) return;
    const open = $("[data-account-delete-open]", form);
    const cancel = $("[data-account-delete-cancel]", dialog);
    const confirm = $("[data-account-delete-confirm]", dialog);
    if (!open || !cancel || !confirm) return;

    open.addEventListener("click", () => {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else if (window.confirm("Удалить аккаунт и все связанные данные?")) {
        markFormBusy(form);
        form.submit();
      }
    });
    cancel.addEventListener("click", () => {
      if (typeof dialog.close === "function") dialog.close();
    });
    confirm.addEventListener("click", () => {
      if (typeof dialog.close === "function") dialog.close();
      markFormBusy(form);
      form.submit();
    });
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog && typeof dialog.close === "function") {
        dialog.close();
      }
    });
  }

  function initUpdatePoll() {
    const holder = $("[data-update-poll]");
    if (!holder || holder.dataset.updatePollBound === "1") return;
    holder.dataset.updatePollBound = "1";
    const url = holder.dataset.statusUrl;
    if (!url) return;
    const requested = holder.dataset.requestId || "";
    const live = $("[data-update-live-text]");
    let attempts = 0;
    let stopped = false;
    let timer = null;
    const setText = (text) => {
      if (live && text) live.textContent = text;
    };
    const stop = () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
    const poll = async () => {
      if (stopped || !document.body.contains(holder)) return;
      attempts++;
      try {
        const response = await fetch(url, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          cache: "no-store",
        });
        if (!response.ok) throw new Error("status request failed");
        const data = await response.json();
        if (data.state === "queued" || data.state === "running") {
          setText(
            data.message ||
              (data.state === "queued"
                ? "Запрос передан обработчику обновления…"
                : "Пересобираем образ и перезапускаем панель…")
          );
        }
        const matches = !requested || data.request_id === requested;
        if (matches && (data.state === "success" || data.state === "error")) {
          stop();
          const nextUrl = new URL(window.location.href);
          nextUrl.searchParams.delete("update_requested");
          nextUrl.searchParams.set(
            data.state === "success" ? "updated" : "update_error",
            "1"
          );
          window.location.replace(nextUrl.toString());
          return;
        }
      } catch (error) {
        // Контейнер перезапускается: продолжаем ждать и опрашивать снова.
        setText("Панель перезапускается… Ждём, пока контейнер снова станет доступен.");
      }
      if (attempts < 70) {
        timer = setTimeout(poll, 2500);
      } else {
        setText(
          "Обновление занимает больше времени, чем ожидалось. Проверьте статус на странице или лог обработчика на хосте."
        );
      }
    };
    timer = setTimeout(poll, 700);
  }

  function initRegisterValidation() {
    const form = $("[data-register-form]");
    if (!form || form.dataset.registerBound === "1") return;
    form.dataset.registerBound = "1";
    const box = $("[data-register-error]", form);
    const username = form.elements.username;
    const email = form.elements.email;
    const password = form.elements.password;
    const password2 = form.elements.password2;
    const terms = form.elements.terms;

    const fail = (message, field) => {
      if (box) {
        box.textContent = message;
        box.hidden = false;
        box.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      if (field) field.focus();
    };

    form.addEventListener("submit", (event) => {
      const loginValue = username ? username.value.trim() : "";
      const emailValue = email ? email.value.trim() : "";
      const passwordValue = password ? password.value : "";
      const repeatValue = password2 ? password2.value : "";
      if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$/.test(loginValue)) {
        event.preventDefault();
        fail("Логин: 3–32 символа, латиница, цифры, точка, дефис или _", username);
      } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(emailValue)) {
        event.preventDefault();
        fail("Укажите корректный e-mail для восстановления пароля", email);
      } else if (passwordValue.length < 8 || passwordValue.length > 200) {
        event.preventDefault();
        fail("Пароль должен содержать минимум 8 символов", password);
      } else if (passwordValue === passwordValue.toLowerCase() && /^[a-z]+$/.test(passwordValue)) {
        event.preventDefault();
        fail("Добавьте в пароль цифры или заглавные буквы — так надёжнее", password);
      } else if (passwordValue !== repeatValue) {
        event.preventDefault();
        fail("Пароли не совпадают. Проверьте повторный пароль.", password2);
      } else if (terms && !terms.checked) {
        event.preventDefault();
        fail("Подтвердите согласие с условиями и политикой конфиденциальности", terms);
      }
    });

    form.addEventListener("input", () => {
      if (box) box.hidden = true;
    });
  }

  let guideDialogBound = false;

  function initGuideHelp() {
    const dialog = $("[data-guide-dialog]");
    if (!dialog || guideDialogBound) return;
    guideDialogBound = true;
    const title = $("[data-guide-title]", dialog);
    const body = $("[data-guide-body]", dialog);
    const closeButton = $("[data-guide-close]", dialog);
    if (!title || !body) return;

    const close = () => {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    };
    const open = (name, text) => {
      title.textContent = name || "Инструкция";
      body.textContent = text;
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    };

    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-guide-help]");
      if (!trigger) return;
      event.preventDefault();
      const card = trigger.closest(".connect-app");
      const textNode = card && $("[data-guide-text]", card);
      const nameNode = card && $(".connect-app-head strong", card);
      const text = textNode ? (textNode.textContent || "").trim() : "";
      if (!text) return;
      open(nameNode ? (nameNode.textContent || "").trim() : "Инструкция", text);
    });

    if (closeButton) closeButton.addEventListener("click", close);
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) close();
    });
  }

  let appOpenClickBound = false;

  function isTelegramMiniApp() {
    const tg = window.Telegram && window.Telegram.WebApp;
    if (!tg) return false;
    if (tg.initData || (tg.initDataUnsafe && tg.initDataUnsafe.user)) return true;
    if (tg.platform && tg.platform !== "unknown") return true;
    try {
      if (window.sessionStorage.getItem("shopweb-telegram-mini-app") === "1") {
        return true;
      }
    } catch (error) { /* приватный режим */ }
    return Boolean(window.TelegramWebviewProxy);
  }

  function initAppOpen() {
    const tg = window.Telegram && window.Telegram.WebApp;
    const inTelegram = isTelegramMiniApp();

    if (!appOpenClickBound) {
      appOpenClickBound = true;
      document.addEventListener("click", (event) => {
        const link = event.target.closest("[data-app-open]");
        if (!link || !inTelegram) return;
        const openUrl = link.dataset.appOpenUrl || "";
        if (!openUrl) return;
        event.preventDefault();
        try {
          if (tg && typeof tg.openLink === "function") {
            tg.openLink(openUrl, { try_instant_view: false });
          } else {
            window.location.href = openUrl;
          }
        } catch (error) {
          window.location.href = openUrl;
        }
      });
    }

    $$("[data-app-open-auto]").forEach((holder) => {
      if (holder.dataset.appOpenAutoBound === "1") return;
      holder.dataset.appOpenAutoBound = "1";
      const deepLink = holder.dataset.appDeepLink || "";
      if (!deepLink) return;
      const open = () => {
        window.location.href = deepLink;
      };
      const button = $("[data-app-open-button]", holder);
      if (button) {
        button.addEventListener("click", (event) => {
          event.preventDefault();
          open();
        });
      }
      setTimeout(open, 350);
    });
  }

  function initAdminInboundMap() {
    const panel = document.getElementById("inbound-settings");
    if (!panel || panel.tagName !== "DETAILS") return;
    const sync = () => {
      if (window.location.hash === "#inbound-settings") panel.open = true;
    };
    sync();
    if (panel.dataset.hashBound !== "1") {
      panel.dataset.hashBound = "1";
      window.addEventListener("hashchange", sync);
    }
  }

  function initContent() {
    initToasts();
    initCopy();
    initSubscriptionQr();
    initSubscriptionSections();
    initExtendedProtocols();
    initPassword();
    initSubscriptionLinkPrivacy();
    initSubmitBusy();
    initConfirm();
    initFileImports();
    initLogoPicker();
    initAdminSidebar();
    initAdminInboundMap();
    initAccountDelete();
    initUpdatePoll();
    initGuideHelp();
    initAppOpen();
    initYooKassaWidgets();
    initHostFilter();
    initAmountPresets();
    initHostTests();
    initOrderPoll();
    initPlanOptions();
    initKeyActions();
    initPlanOptionRows();
    initEmailVerifiedSignal();
    initVerifyPoll();
    initVerifyDone();
    initCharts();
    initTables();
    initRegisterValidation();
    initReveal();
  }

  function syncAdminNav() {
    const path = window.location.pathname.replace(/\/$/, "");
    $$(".admin-nav-link[data-pjax]").forEach((link) => {
      const linkPath = new URL(link.href, window.location.href).pathname.replace(/\/$/, "");
      const active = linkPath.endsWith("/admin")
        ? path === linkPath
        : path === linkPath || path.startsWith(linkPath + "/");
      link.classList.toggle("is-active", active);
    });
  }

  function initPjax() {
    const content = $(".admin-content") || $("main.site-main");
    if (!content) return;
    const isAdmin = content.classList.contains("admin-content");
    const selector = isAdmin ? ".admin-content" : "main.site-main";
    const progress = document.createElement("div");
    progress.className = "pjax-progress";
    document.body.appendChild(progress);
    let loading = false;

    const setLoading = (active) => {
      loading = active;
      progress.classList.toggle("is-active", active);
      content.classList.toggle("is-pjax-loading", active);
    };

    async function navigate(url, push) {
      if (loading) return;
      setLoading(true);
      try {
        const response = await fetch(url, {
          headers: { "X-PJAX": "1", Accept: "text/html" },
          credentials: "same-origin",
        });
        if (!response.ok || response.redirected) {
          window.location.href = response.url || url;
          return;
        }
        const html = await response.text();
        const doc = new DOMParser().parseFromString(html, "text/html");
        const replacement = doc.querySelector(selector);
        if (!replacement) {
          window.location.href = url;
          return;
        }
        content.innerHTML = replacement.innerHTML;
        document.title = doc.title || document.title;
        if (push) window.history.pushState({ pjax: true }, "", url);
        if (isAdmin) {
          const newTitle = doc.querySelector(".admin-topbar-title");
          const oldTitle = $(".admin-topbar-title");
          if (newTitle && oldTitle) oldTitle.innerHTML = newTitle.innerHTML;
          const newActions = doc.querySelector(".admin-topbar-actions");
          const oldActions = $(".admin-topbar-actions");
          if (newActions && oldActions) oldActions.innerHTML = newActions.innerHTML;
          syncAdminNav();
        }
        initContent();
        initScripts(content);
        window.scrollTo({ top: 0, behavior: "auto" });
      } catch (error) {
        window.location.href = url;
      } finally {
        setLoading(false);
      }
    }

    document.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest("a[data-pjax]");
      if (!link || link.target === "_blank" || link.hasAttribute("download")) return;
      const url = new URL(link.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname === window.location.pathname && url.search === window.location.search) {
        event.preventDefault();
        return;
      }
      event.preventDefault();
      navigate(url.href, true);
    });

    window.addEventListener("popstate", () => {
      navigate(window.location.href, false);
    });
  }

  onReady(() => {
    initHeader();
    initAnchors();
    initPjax();
    initContent();
  });
})();
