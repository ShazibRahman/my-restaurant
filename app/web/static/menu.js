(function () {
  const form = document.getElementById('cart-form');
  const key = form.dataset.cartKey;
  const requestKey = form.dataset.requestKey;
  const symbol = form.dataset.currencySymbol || '';
  const canOrder = form.dataset.canOrder !== 'false';
  const cards = Array.from(document.querySelectorAll('[data-menu-item]'));
  let cart = {};
  try { cart = JSON.parse(localStorage.getItem(key) || '{}') || {}; } catch (e) { cart = {}; }
  const cardIds = new Set(cards.map(card => card.dataset.itemId));
  Object.keys(cart).forEach(id => {
    if (!cardIds.has(id) || !(Number.isInteger(cart[id]) && cart[id] > 0)) delete cart[id];
  });
  try { localStorage.setItem(key, JSON.stringify(cart)); } catch (e) {}

  const requestIdPattern = /^[A-Za-z0-9_-]{16,64}$/;
  const requestIdInput = document.getElementById('order-request-id');
  function generateRequestId() {
    try {
      if (window.crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
      if (window.crypto && typeof crypto.getRandomValues === 'function') {
        const bytes = new Uint8Array(16);
        crypto.getRandomValues(bytes);
        return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
      }
    } catch (e) {}
    let fallback = '';
    for (let i = 0; i < 32; i++) fallback += Math.floor(Math.random() * 16).toString(16);
    return fallback;
  }
  function refreshRequestId(forceNew) {
    let token = null;
    if (!forceNew) {
      try { token = localStorage.getItem(requestKey); } catch (e) {}
    }
    if (typeof token !== 'string' || !requestIdPattern.test(token)) {
      token = generateRequestId();
      try { localStorage.setItem(requestKey, token); } catch (e) {}
    }
    if (requestIdInput) requestIdInput.value = token;
    return token;
  }
  let requestId = refreshRequestId(false);
  const err = new URLSearchParams(window.location.search).get('err') || '';
  if (err.includes('already submitted') || err.includes('already used')) {
    requestId = refreshRequestId(true);
  }
  window.addEventListener('pageshow', function (event) {
    if (!event.persisted) return;
    requestId = refreshRequestId(true);
    const placeBtn = document.getElementById('place-order-btn');
    if (!placeBtn) return;
    placeBtn.dataset.locked = '';
    placeBtn.textContent = 'Place order';
    render();
  });

  function save() {
    const clean = {};
    Object.keys(cart).forEach(k => { if (cart[k] > 0) clean[k] = cart[k]; });
    cart = clean;
    try { localStorage.setItem(key, JSON.stringify(cart)); } catch (e) {}
    render();
  }
  function render() {
    let totalCents = 0;
    const linesWrap = document.getElementById('cart-lines');
    linesWrap.textContent = '';
    cards.forEach(card => {
      const id = card.dataset.itemId;
      const qty = cart[id] || 0;
      card.querySelector('[data-qty-display]').textContent = qty;
      const decBtn = card.querySelector('[data-dec]');
      const incBtn = card.querySelector('[data-inc]');
      if (decBtn) decBtn.disabled = !canOrder || qty <= 0;
      if (incBtn) {
        incBtn.disabled = !canOrder || qty >= 20;
        incBtn.title = qty >= 20 ? "Maximum 20 per item" : "";
      }
      if (qty > 0) {
        const price = parseInt(card.dataset.priceCents, 10) || 0;
        totalCents += price * qty;
        const row = document.createElement('div');
        row.className = 'cart-line';
        const left = document.createElement('span');
        left.className = 't';
        left.textContent = qty + ' × ' + card.dataset.name + ' (' + (card.dataset.veg === '1' ? 'Veg' : 'Non-veg') + ')';
        const right = document.createElement('span');
        right.textContent = formatMoney(price * qty, symbol);
        row.appendChild(left);
        row.appendChild(right);
        linesWrap.appendChild(row);
      }
    });
    if (!linesWrap.children.length) {
      const empty = document.createElement('div');
      empty.className = 'cart-empty';
      empty.textContent = 'Your cart is empty — add something from the menu.';
      linesWrap.appendChild(empty);
    }
    document.getElementById('cart-total').textContent = formatMoney(totalCents, symbol);
    form.dataset.empty = Object.keys(cart).length ? "false" : "true";
    const btn = document.getElementById('place-order-btn');
    if (btn && !btn.dataset.locked) btn.disabled = !canOrder || Object.keys(cart).length === 0;
  }
  function announceCart(message) {
    const status = document.getElementById('cart-status');
    if (status) status.textContent = message;
  }
  cards.forEach(card => {
    card.querySelector('[data-inc]').addEventListener('click', () => {
      if (!canOrder) return;
      const id = card.dataset.itemId;
      cart[id] = Math.min(20, (cart[id] || 0) + 1);
      save();
      announceCart('Added ' + card.dataset.name + ', quantity ' + cart[id] + '. Total ' + document.getElementById('cart-total').textContent + '.');
    });
    card.querySelector('[data-dec]').addEventListener('click', () => {
      if (!canOrder) return;
      const id = card.dataset.itemId;
      cart[id] = Math.max(0, (cart[id] || 0) - 1);
      save();
      announceCart((cart[id] ? 'Updated ' + card.dataset.name + ', quantity ' + cart[id] : 'Removed ' + card.dataset.name) + '. Total ' + document.getElementById('cart-total').textContent + '.');
    });
  });
  form.addEventListener('submit', function (e) {
    if (!canOrder) { e.preventDefault(); return; }
    if (!Object.keys(cart).length) { e.preventDefault(); return; }
    const btn = document.getElementById('place-order-btn');
    if (btn && (btn.disabled || btn.dataset.locked)) { e.preventDefault(); return; }
    document.getElementById('cart-json').value = JSON.stringify(cart);
    if (requestIdInput) requestIdInput.value = requestId;
    if (btn) {
      btn.dataset.locked = '1';
      btn.disabled = true;
      btn.textContent = 'Placing…';
    }
  });
  const btn = document.getElementById('place-order-btn');
  if (btn) btn.dataset.locked = '';

  const ordersLinks = document.querySelectorAll('[data-orders-link]');
  const menuInfo = document.getElementById('menu-info');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  function scrollBehavior() { return reducedMotion.matches ? 'auto' : 'smooth'; }
  function showMenuWarning(message) {
    const serverFlash = document.querySelector('.customer-wrap > .flash.info:not(#menu-info)');
    const target = serverFlash || menuInfo;
    if (!target) return;
    if (target === menuInfo) menuInfo.hidden = false;
    else if (menuInfo) menuInfo.hidden = true;
    target.textContent = message;
    target.tabIndex = -1;
    target.focus({preventScroll: true});
    target.scrollIntoView({behavior: scrollBehavior(), block: 'nearest'});
  }
  function disableOrdersLinks() {
    ordersLinks.forEach(link => {
      link.classList.add('is-disabled');
      link.setAttribute('aria-disabled', 'true');
      link.removeAttribute('href');
    });
  }
  ordersLinks.forEach(link => {
    link.addEventListener('click', async function (event) {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (link.dataset.ordersDisabled === 'true') {
        showMenuWarning('No orders yet for this table. Add items and place an order first.');
        return;
      }
      try {
        const response = await fetch(link.getAttribute('href') || '/orders', {
          cache: 'no-store', redirect: 'follow', headers: {'Accept': 'text/html'},
        });
        const finalPath = new URL(response.url).pathname;
        if (response.ok && finalPath === '/orders') {
          window.location.href = response.url;
        } else if (finalPath === '/menu') {
          disableOrdersLinks();
          showMenuWarning('No orders yet for this table. Add items and place an order first.');
        } else if (finalPath === '/') {
          disableOrdersLinks();
          showMenuWarning('Your session has expired. Please scan the QR code on your table again.');
        } else if (response.status === 403) {
          const qrChanged = /QR code changed/i.test(await response.clone().text());
          disableOrdersLinks();
          showMenuWarning(qrChanged
            ? 'This table\'s QR code changed. Please scan the current QR code on your table again.'
            : 'This table was reset. Please scan the QR code again.');
        } else {
          showMenuWarning('Could not load orders right now. Please try again.');
        }
      } catch (e) {
        showMenuWarning('Could not load orders right now. Please try again.');
      }
    });
  });

  // Veg-only filter (display only; existing cart untouched)
  const vegToggle = document.getElementById('veg-only');
  function applyVeg() {
    const onlyVeg = vegToggle.checked;
    cards.forEach(card => {
      const hide = onlyVeg && card.dataset.veg !== '1';
      card.hidden = hide;
    });
    document.querySelectorAll('[data-category-block]').forEach(block => {
      const visible = Array.from(block.querySelectorAll('[data-menu-item]')).some(c => !c.hidden);
      block.hidden = !visible;
      const link = document.querySelector('.cat-nav a[href="#' + block.id + '"]');
      if (link) link.hidden = block.hidden;
    });
  }
  try { vegToggle.checked = localStorage.getItem('vegOnly') === '1'; } catch (e) {}
  vegToggle.addEventListener('change', function () {
    try { localStorage.setItem('vegOnly', vegToggle.checked ? '1' : '0'); } catch (e) {}
    applyVeg();
  });
  applyVeg();
  render();
})();
