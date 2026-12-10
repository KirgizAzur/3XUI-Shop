/* 3XUI Shop — клиентские улучшения (без зависимостей) */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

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

    const sidebarToggle = $("[data-sidebar-toggle]");
    const sidebar = $("#adminSidebar");
    const backdrop = $("[data-sidebar-backdrop]");
    if (sidebarToggle && sidebar) {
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

    document.addEventListener("click", (event) => {
      $$(".user-menu[open]").forEach((menu) => {
        if (!menu.contains(event.target)) menu.removeAttribute("open");
      });
    });
  }

  function initToasts() {
    $$(".toast").forEach((toast) => {
      const close = $("[data-toast-close]", toast);
      if (close) close.addEventListener("click", () => hideToast(toast));
      setTimeout(() => hideToast(toast), 6500);
    });
  }

  function initCopy() {
    $$("[data-copy-from]").forEach((button) => {
      button.addEventListener("click", async () => {
        let source = null;
        if (button.dataset.copyFrom === "prev") {
          let node = button.previousElementSibling;
          while (node && !node.matches("input, textarea, [data-copy-value]")) node = node.previousElementSibling;
          source = node;
        } else {
          source = $(button.dataset.copyFrom);
        }
        const text = source ? (source.value || source.textContent || "") : (button.dataset.copy || "");
        const ok = await copyText(text.trim());
        showToast(ok ? "Скопировано в буфер обмена" : "Не удалось скопировать — выделите текст вручную", ok ? "success" : "danger");
        if (ok) {
          const original = button.innerHTML;
          button.innerHTML = "✓ Скопировано";
          setTimeout(() => { button.innerHTML = original; }, 1600);
        }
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

  function initConfirm() {
    $$("form[data-confirm]").forEach((form) => {
      form.addEventListener("submit", (event) => {
        if (!window.confirm(form.dataset.confirm || "Продолжить?")) {
          event.preventDefault();
        }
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

  function initOrderPoll() {
    const holder = $("[data-order-poll]");
    if (!holder) return;
    const url = holder.dataset.statusUrl;
    if (!url) return;
    let attempts = 0;
    const timer = setInterval(async () => {
      attempts++;
      if (attempts > 180 || document.hidden) return;
      try {
        const response = await fetch(url, { headers: { Accept: "application/json" } });
        if (!response.ok) return;
        const data = await response.json();
        if (data.completed) {
          clearInterval(timer);
          showToast("Оплата получена! Подписка выдана.", "success");
          setTimeout(() => window.location.reload(), 700);
        } else if (data.status === "failed") {
          clearInterval(timer);
          showToast(data.error || "Не удалось выдать подписку. Мы уже разбираемся.", "danger");
          setTimeout(() => window.location.reload(), 900);
        }
      } catch (e) { /* игнорируем сетевые ошибки */ }
    }, 5000);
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
    gradient.addColorStop(0, "rgba(91,140,255,.85)");
    gradient.addColorStop(1, "rgba(91,140,255,.12)");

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

  onReady(() => {
    initHeader();
    initToasts();
    initCopy();
    initPassword();
    initConfirm();
    initAmountPresets();
    initHostTests();
    initOrderPoll();
    initCharts();
    initReveal();
  });
})();
