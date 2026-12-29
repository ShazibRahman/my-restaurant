(function () {
  const root = document.getElementById('orders-root');
  if (new URLSearchParams(window.location.search).has('placed')) {
    try { localStorage.removeItem(root.dataset.cartKey); } catch (e) {}
    try { localStorage.removeItem(root.dataset.requestKey); } catch (e) {}
    history.replaceState(null, "", "/orders");
  }
})();
