(function () {
  const root = document.getElementById('orders-root');
  if (!root) return;
  if (new URLSearchParams(window.location.search).has('placed')) {
    try { localStorage.removeItem(root.dataset.cartKey); } catch (e) {}
    try { localStorage.removeItem(root.dataset.requestKey); } catch (e) {}
    history.replaceState(null, "", "/orders");
  }
  document.querySelectorAll('[data-edit-countdown]').forEach(function (countdown) {
    const box = countdown.closest('[data-edit-box]');
    const remainingEl = countdown.querySelector('[data-edit-remaining]');
    const lockedMessage = box ? box.querySelector('[data-edit-locked-message]') : null;
    let remaining = parseInt(countdown.dataset.seconds || '0', 10) || 0;
    function lockControls() {
      if (box) {
        box.querySelectorAll('input, button').forEach(function (control) { control.disabled = true; });
      }
      countdown.hidden = true;
      if (lockedMessage) lockedMessage.hidden = false;
    }
    function tick() {
      if (remaining <= 0) {
        lockControls();
        return;
      }
      if (remainingEl) remainingEl.textContent = String(remaining);
      remaining -= 1;
      window.setTimeout(tick, 1000);
    }
    tick();
  });
})();
