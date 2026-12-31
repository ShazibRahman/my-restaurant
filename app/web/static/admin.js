  (function () {
    const body = document.body;
    const sidebar = document.getElementById("admin-sidebar");
    const collapseBtn = document.getElementById("sidebar-toggle");
    const openBtn = document.getElementById("sidebar-open");
    const closeBtn = document.getElementById("sidebar-close");
    const overlay = document.getElementById("sidebar-overlay");
    if (sidebar) {
      try {
        if (localStorage.getItem("adminSidebarCollapsed") === "1") body.classList.add("sidebar-collapsed");
      } catch (e) {}
      const syncCollapseLabel = function () {
        if (!collapseBtn) return;
        const collapsed = body.classList.contains("sidebar-collapsed");
        collapseBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
        collapseBtn.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
        collapseBtn.title = collapsed ? "Expand navigation" : "Collapse navigation";
      };
      if (collapseBtn) {
        collapseBtn.addEventListener("click", function () {
          body.classList.toggle("sidebar-collapsed");
          try {
            localStorage.setItem("adminSidebarCollapsed", body.classList.contains("sidebar-collapsed") ? "1" : "0");
          } catch (e) {}
          syncCollapseLabel();
        });
      }
      const closeMobile = function () {
        body.classList.remove("sidebar-open");
        if (openBtn) openBtn.setAttribute("aria-expanded", "false");
      };
      if (openBtn) {
        openBtn.addEventListener("click", function () {
          body.classList.toggle("sidebar-open");
          openBtn.setAttribute("aria-expanded", body.classList.contains("sidebar-open") ? "true" : "false");
        });
      }
      if (closeBtn) closeBtn.addEventListener("click", closeMobile);
      if (overlay) overlay.addEventListener("click", closeMobile);
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && body.classList.contains("sidebar-open")) closeMobile();
      });
      sidebar.querySelectorAll(".side-nav a").forEach(function (link) {
        link.addEventListener("click", closeMobile);
      });
      sidebar.querySelectorAll(".nav-section-toggle").forEach(function (toggle) {
        toggle.addEventListener("click", function () {
          const section = toggle.closest(".nav-section");
          if (!section) return;
          const collapsed = section.classList.toggle("is-collapsed");
          toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
        });
      });
      syncCollapseLabel();
    }
    document.querySelectorAll("[data-user-edit]").forEach(function (button) {
      button.addEventListener("click", function () {
        const dialog = document.getElementById(button.dataset.userEdit);
        if (!dialog) return;
        if (typeof dialog.showModal === "function") dialog.showModal();
        else dialog.setAttribute("open", "");
        const firstField = dialog.querySelector('input:not([type="hidden"]), select, textarea');
        if (firstField) firstField.focus();
      });
    });
    document.querySelectorAll("[data-user-edit-close]").forEach(function (button) {
      button.addEventListener("click", function () {
        const dialog = button.closest("dialog");
        if (!dialog) return;
        if (typeof dialog.close === "function") dialog.close();
        else dialog.removeAttribute("open");
      });
    });
    document.querySelectorAll(".user-edit-dialog").forEach(function (dialog) {
      dialog.addEventListener("click", function (event) {
        if (event.target === dialog && typeof dialog.close === "function") dialog.close();
      });
    });
    document.querySelectorAll("[data-print-page]").forEach(function (btn) {
      btn.addEventListener("click", function () { window.print(); });
    });
    const codeInput = document.getElementById("currency-code");
    const symbolInput = document.getElementById("currency-symbol");
    const previewAmount = document.getElementById("currency-preview-amount");
    const previewLine = document.getElementById("currency-preview-line");
    if (codeInput && symbolInput && previewAmount && previewLine) {
      const updatePreview = function () {
        const symbol = symbolInput.value;
        const code = codeInput.value.trim().toUpperCase();
        previewAmount.textContent = symbol + "1250.00";
        previewLine.textContent = "Dishes will show as " + symbol + "250.00 · " + code;
      };
      codeInput.addEventListener("input", updatePreview);
      symbolInput.addEventListener("input", updatePreview);
    }
    const flashErr = document.querySelector(".admin-main .flash.err");
    const flashErrText = flashErr ? flashErr.textContent.toLowerCase() : "";
    if (flashErr && (flashErrText.includes("credential") || flashErrText.includes("password"))) {
      const passwordForm = document.querySelector('form[action$="/settings/password"]');
      const field = passwordForm && passwordForm.querySelector("input");
      if (field) field.focus();
    }
    const bell = document.getElementById("notif-bell");
    const badge = document.getElementById("notif-badge");
    const panel = document.getElementById("notif-panel");
    const list = document.getElementById("notif-list");
    const toasts = document.getElementById("notif-toasts");
    const ordersNavCount = document.getElementById("orders-nav-count");
    const soundBtn = document.getElementById("notif-sound");
    if (!bell || !badge || !panel || !list || !toasts) return;
    const live = document.getElementById("orders-live");
    const isOrdersPage = live !== null;
    const seconds = live ? (parseInt(live.dataset.refreshSeconds, 10) || 10) : 10;
    let lastRevision = live ? (live.dataset.revision || null) : null;
    const currencySymbol = document.body.dataset.currencySymbol || "";
    const adminBase = document.body.dataset.adminBase || "";
    const baseTitle = document.title;
    let known = new Set(Array.from(document.querySelectorAll("[data-order-id]")).map(function (el) { return el.dataset.orderId; }));
    let initialized = isOrdersPage;
    let unread = 0;
    let notifications = [];
    let polling = false;
    let audioCtx = null;
    let soundOn = true;
    try { soundOn = localStorage.getItem("notifSound") !== "0"; } catch (e) {}

    function renderSound() {
      soundBtn.textContent = soundOn ? "Sound on" : "Sound off";
      soundBtn.setAttribute("aria-pressed", soundOn ? "true" : "false");
    }
    renderSound();
    function ensureAudio() {
      try {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        if (!audioCtx) audioCtx = new Ctx();
        const resumed = audioCtx.resume && audioCtx.resume();
        if (resumed && resumed.catch) resumed.catch(function () {});
      } catch (e) {}
    }
    document.addEventListener("pointerdown", ensureAudio, {once: true});
    document.addEventListener("keydown", ensureAudio, {once: true});
    function chime() {
      if (!soundOn || !audioCtx || audioCtx.state !== "running") return;
      try {
        const now = audioCtx.currentTime;
        [784, 1046.5, 1318.5].forEach(function (freq, i) {
          const osc = audioCtx.createOscillator();
          const gain = audioCtx.createGain();
          osc.type = "sine";
          osc.frequency.value = freq;
          const t = now + i * 0.12;
          gain.gain.setValueAtTime(0.0001, t);
          gain.gain.exponentialRampToValueAtTime(0.2, t + 0.02);
          gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.35);
          osc.connect(gain).connect(audioCtx.destination);
          osc.start(t);
          osc.stop(t + 0.4);
        });
      } catch (e) {}
    }
    function updateTitle() {
      document.title = unread > 0 ? "(" + unread + ") New order · Admin" : baseTitle;
    }
    function updateBadge() {
      badge.textContent = String(unread);
      badge.hidden = unread <= 0;
    }
    function formatTime(ts) {
      const date = new Date((Number(ts) || 0) * 1000);
      return String(date.getHours()).padStart(2, "0") + ":" + String(date.getMinutes()).padStart(2, "0");
    }
    function renderList() {
      list.textContent = "";
      if (!notifications.length) {
        const empty = document.createElement("p");
        empty.className = "notif-empty";
        empty.textContent = "No new orders yet.";
        list.appendChild(empty);
        return;
      }
      notifications.forEach(function (n) {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "notif-item";
        const dot = document.createElement("span");
        dot.className = "notif-dot";
        const body = document.createElement("span");
        body.className = "notif-item-body";
        const title = document.createElement("strong");
        title.textContent = "New order #" + n.id;
        const sub = document.createElement("span");
        sub.className = "notif-item-sub";
        sub.textContent = n.table + (n.totalText ? " · " + n.totalText : "");
        body.appendChild(title);
        body.appendChild(sub);
        const time = document.createElement("span");
        time.className = "notif-time";
        time.textContent = n.time;
        item.appendChild(dot);
        item.appendChild(body);
        item.appendChild(time);
        item.addEventListener("click", function () { goToOrder(n.id); closePanel(); });
        list.appendChild(item);
      });
    }
    function goToOrder(id) {
      if (isOrdersPage) {
        const card = document.querySelector('[data-order-id="' + id + '"]');
        if (card) {
          card.classList.remove("is-new");
          void card.offsetWidth;
          card.classList.add("is-new");
          card.scrollIntoView({behavior: "smooth", block: "center"});
        }
      } else {
        location.href = adminBase + "/orders?focus=" + encodeURIComponent(id);
      }
    }
    function addToast(order) {
      if (toasts.querySelector('[data-toast-order-id="' + order.id + '"]')) return;
      const toast = document.createElement("div");
      toast.className = "toast order-toast";
      toast.dataset.toastOrderId = order.id;
      toast.setAttribute("role", "alert");
      const icon = document.createElement("span");
      icon.className = "toast-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.innerHTML = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"></path><path d="M13.73 21a2 2 0 0 1-3.46 0"></path></svg>';
      const text = document.createElement("div");
      text.className = "toast-text";
      const strong = document.createElement("strong");
      strong.textContent = "New order #" + order.id;
      const sub = document.createElement("span");
      sub.className = "small";
      sub.textContent = order.table + (order.totalText ? " · " + order.totalText : "") + " · tap to view";
      text.appendChild(strong);
      text.appendChild(sub);
      const dismiss = document.createElement("button");
      dismiss.type = "button";
      dismiss.className = "toast-dismiss";
      dismiss.setAttribute("aria-label", "Dismiss notification");
      dismiss.textContent = "×";
      function clear() {
        if (toast.isConnected) toast.remove();
      }
      toast.addEventListener("click", function () { goToOrder(order.id); clear(); });
      dismiss.addEventListener("click", function (e) { e.stopPropagation(); clear(); });
      toast.appendChild(icon);
      toast.appendChild(text);
      toast.appendChild(dismiss);
      toasts.appendChild(toast);
      window.setTimeout(clear, 12000);
    }
    function openPanel() {
      panel.hidden = false;
      bell.setAttribute("aria-expanded", "true");
      ensureAudio();
      if (unread > 0) {
        fetch(adminBase + "/notifications/read", {method: "POST"})
          .then(function (res) {
            if (!res.ok) return;
            unread = 0;
            updateBadge();
            updateTitle();
          })
          .catch(function () {});
      }
    }
    function closePanel() {
      panel.hidden = true;
      bell.setAttribute("aria-expanded", "false");
    }
    bell.addEventListener("click", function (e) {
      e.stopPropagation();
      if (panel.hidden) openPanel(); else closePanel();
    });
    document.addEventListener("click", function (e) {
      if (!panel.hidden && !panel.contains(e.target) && e.target !== bell && !bell.contains(e.target)) closePanel();
    });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") closePanel(); });
    soundBtn.addEventListener("click", function () {
      soundOn = !soundOn;
      try { localStorage.setItem("notifSound", soundOn ? "1" : "0"); } catch (e) {}
      renderSound();
      ensureAudio();
      if (soundOn) chime();
    });

    async function refreshOrdersPage() {
      const current = document.getElementById("orders-live");
      if (!current) return true;
      const res = await fetch(adminBase + "/orders", {cache: "no-store"});
      if (!res.ok) return false;
      const html = await res.text();
      const doc = new DOMParser().parseFromString(html, "text/html");
      const fresh = doc.getElementById("orders-live");
      if (!fresh) return false;
      const active = document.activeElement;
      const editing = active && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName);
      const openDrawer = document.querySelector("details[open], dialog[open]");
      if (editing || openDrawer) return false;
      if (fresh.innerHTML !== current.innerHTML) current.innerHTML = fresh.innerHTML;
      return true;
    }
    async function poll() {
      if (polling || document.hidden) return;
      polling = true;
      try {
        const res = await fetch(adminBase + "/orders/live", {cache: "no-store"});
        if (!res.ok) return;
        const payload = await res.json();
        const freshOrders = (payload.orders || []).map(function (o) {
          const cents = Number(o.total_cents) || 0;
          return {
            id: String(o.id),
            table: o.table_name || "Table",
            totalCents: cents,
            totalText: formatMoney(cents, currencySymbol),
          };
        });
        const freshNotifications = (payload.notifications || []).map(function (n) {
          const cents = Number(n.total_cents) || 0;
          return {
            id: String(n.id),
            table: n.table_name || "Table",
            totalText: formatMoney(cents, currencySymbol),
            time: formatTime(n.created_at),
          };
        });
        if (ordersNavCount) {
          ordersNavCount.textContent = String(freshOrders.length);
          ordersNavCount.hidden = freshOrders.length <= 0;
        }
        if (!initialized) {
          freshOrders.forEach(function (o) { known.add(o.id); });
          initialized = true;
        } else {
          const newOrders = freshOrders.filter(function (o) { return !known.has(o.id); });
          if (newOrders.length) {
            newOrders.forEach(function (o) {
              known.add(o.id);
              addToast(o);
            });
            chime();
          }
        }
        unread = Math.max(0, parseInt(payload.unread_count, 10) || 0);
        notifications = freshNotifications;
        renderList();
        updateBadge();
        updateTitle();
        if (isOrdersPage && payload.revision && payload.revision !== lastRevision) {
          if (await refreshOrdersPage()) lastRevision = payload.revision;
        }
      } catch (e) {
      } finally {
        polling = false;
      }
    }
    const focusId = new URLSearchParams(location.search).get("focus");
    if (focusId && /^\d+$/.test(focusId) && isOrdersPage) {
      const card = document.querySelector('[data-order-id="' + focusId + '"]');
      if (card) {
        card.classList.add("is-new");
        card.scrollIntoView({behavior: "smooth", block: "center"});
      }
    }
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) poll();
    });
    poll();
    setInterval(poll, seconds * 1000);
  })();
