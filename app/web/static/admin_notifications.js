(function () {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const scrollBehavior = function () { return reducedMotion.matches ? "auto" : "smooth"; };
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
  function setOrdersStale(show) {
    const stale = document.getElementById("orders-stale");
    if (stale) stale.hidden = !show;
  }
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
  let lastNotifSignature = null;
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
    if (bell) bell.setAttribute("aria-label", "Order notifications, " + unread + " unread");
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
      item.addEventListener("click", function () { goToOrder(n.id); closePanel(true); });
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
        card.scrollIntoView({behavior: scrollBehavior(), block: "center"});
        return;
      }
    }
    location.href = adminBase + "/orders?focus=" + encodeURIComponent(id);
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
    const action = document.createElement("button");
    action.type = "button";
    action.className = "toast-main";
    const text = document.createElement("span");
    text.className = "toast-text";
    const strong = document.createElement("strong");
    strong.textContent = "New order #" + order.id;
    const sub = document.createElement("span");
    sub.className = "small";
    sub.textContent = order.table + (order.totalText ? " · " + order.totalText : "") + " · view";
    text.appendChild(strong);
    text.appendChild(sub);
    action.appendChild(icon);
    action.appendChild(text);
    const dismiss = document.createElement("button");
    dismiss.type = "button";
    dismiss.className = "toast-dismiss";
    dismiss.setAttribute("aria-label", "Dismiss notification");
    dismiss.textContent = "×";
    function clear() {
      if (toast.isConnected) toast.remove();
    }
    action.addEventListener("click", function () { goToOrder(order.id); clear(); });
    dismiss.addEventListener("click", function (e) { e.stopPropagation(); clear(); });
    toast.appendChild(action);
    toast.appendChild(dismiss);
    toasts.appendChild(toast);
    window.setTimeout(clear, 12000);
  }
  function openPanel() {
    panel.hidden = false;
    bell.setAttribute("aria-expanded", "true");
    ensureAudio();
    const first = panel.querySelector(".notif-item, button");
    if (first) first.focus();
    else panel.focus();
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
  function closePanel(returnFocus) {
    if (panel.hidden) return;
    panel.hidden = true;
    bell.setAttribute("aria-expanded", "false");
    if (returnFocus) bell.focus();
  }
  bell.addEventListener("click", function (e) {
    e.stopPropagation();
    if (panel.hidden) openPanel(); else closePanel(true);
  });
  document.addEventListener("click", function (e) {
    if (!panel.hidden && !panel.contains(e.target) && e.target !== bell && !bell.contains(e.target)) closePanel(false);
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") closePanel(true); });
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
    const focusedControl = active && !["BODY", "HTML"].includes(active.tagName) && current.contains(active);
    const openDrawer = document.querySelector("details[open], dialog[open]");
    if (editing || focusedControl || openDrawer) return false;
    if (fresh.innerHTML !== current.innerHTML) current.innerHTML = fresh.innerHTML;
    return true;
  }
  async function poll() {
    if (polling || document.hidden) return;
    polling = true;
    try {
      const res = await fetch(adminBase + "/orders/live", {cache: "no-store"});
      if (!res.ok) {
        setOrdersStale(true);
        return;
      }
      const payload = await res.json();
      setOrdersStale(false);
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
      const signature = JSON.stringify(notifications);
      if (signature !== lastNotifSignature && (panel.hidden || !panel.contains(document.activeElement))) {
        lastNotifSignature = signature;
        renderList();
      }
      updateBadge();
      updateTitle();
      if (isOrdersPage && payload.revision && payload.revision !== lastRevision) {
        if (await refreshOrdersPage()) lastRevision = payload.revision;
      }
    } catch (e) {
      setOrdersStale(true);
    } finally {
      polling = false;
    }
  }
  const focusId = new URLSearchParams(location.search).get("focus");
  if (focusId && /^\d+$/.test(focusId) && isOrdersPage) {
    const card = document.querySelector('[data-order-id="' + focusId + '"]');
    if (card) {
      card.classList.add("is-new");
      card.scrollIntoView({behavior: scrollBehavior(), block: "center"});
    }
  }
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) poll();
  });
  poll();
  setInterval(poll, seconds * 1000);
})();
