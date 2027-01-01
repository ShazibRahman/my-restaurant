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
    const mainEl = document.getElementById("admin-main");
    const mobilebar = document.querySelector(".admin-mobilebar");
    const mobileQuery = window.matchMedia("(max-width: 980px)");
    const drawerOpen = function () { return body.classList.contains("sidebar-open"); };
    const syncDrawerInert = function () {
      const mobile = mobileQuery.matches;
      const open = drawerOpen();
      sidebar.inert = mobile && !open;
      if (mainEl) mainEl.inert = mobile && open;
      if (mobilebar) mobilebar.inert = mobile && open;
      if (overlay) overlay.tabIndex = open ? 0 : -1;
    };
    const focusableInDrawer = function () {
      return Array.from(sidebar.querySelectorAll("a, button:not([disabled]), summary, input, select, textarea"))
        .filter(function (el) { return el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden"; });
    };
    const openMobile = function () {
      if (!mobileQuery.matches || drawerOpen()) return;
      body.classList.add("sidebar-open");
      if (openBtn) openBtn.setAttribute("aria-expanded", "true");
      syncDrawerInert();
      const target = sidebar.querySelector(".side-nav a.active") || closeBtn || focusableInDrawer()[0];
      if (target) target.focus();
    };
    const closeMobile = function (returnFocus) {
      if (!drawerOpen()) return;
      body.classList.remove("sidebar-open");
      if (openBtn) openBtn.setAttribute("aria-expanded", "false");
      syncDrawerInert();
      if (returnFocus && openBtn) openBtn.focus();
    };
    if (openBtn) openBtn.addEventListener("click", openMobile);
    if (closeBtn) closeBtn.addEventListener("click", function () { closeMobile(true); });
    if (overlay) overlay.addEventListener("click", function () { closeMobile(true); });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && drawerOpen()) {
        event.preventDefault();
        closeMobile(true);
        return;
      }
      if (event.key === "Tab" && drawerOpen()) {
        const focusables = focusableInDrawer();
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    });
    sidebar.querySelectorAll(".side-nav a").forEach(function (link) {
      link.addEventListener("click", function () { closeMobile(false); });
    });
    mobileQuery.addEventListener("change", function () {
      if (!mobileQuery.matches) { body.classList.remove("sidebar-open"); if (openBtn) openBtn.setAttribute("aria-expanded", "false"); }
      syncDrawerInert();
    });
    syncDrawerInert();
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
  function closeUserDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.close === "function") dialog.close();
    else {
      dialog.removeAttribute("open");
      dialog.dispatchEvent(new Event("close"));
    }
  }
  document.querySelectorAll("[data-user-edit]").forEach(function (button) {
    button.addEventListener("click", function () {
      const dialog = document.getElementById(button.dataset.userEdit);
      if (!dialog) return;
      dialog._returnFocus = button;
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
      const firstField = dialog.querySelector('input:not([type="hidden"]), select, textarea');
      if (firstField) firstField.focus();
    });
  });
  document.querySelectorAll("[data-user-edit-close]").forEach(function (button) {
    button.addEventListener("click", function () {
      closeUserDialog(button.closest("dialog"));
    });
  });
  document.querySelectorAll(".user-edit-dialog").forEach(function (dialog) {
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog) closeUserDialog(dialog);
    });
    dialog.addEventListener("close", function () {
      const trigger = dialog._returnFocus;
      dialog._returnFocus = null;
      if (trigger && trigger.isConnected) {
        try { trigger.focus({preventScroll: true}); } catch (e) { trigger.focus(); }
      }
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
  const flashErr = document.querySelector(".admin-main .flash.err:not([hidden])");
  const flashErrText = flashErr ? flashErr.textContent.toLowerCase() : "";
  if (flashErr) {
    flashErr.setAttribute("tabindex", "-1");
    flashErr.focus();
  }
  if (flashErr && (flashErrText.includes("credential") || flashErrText.includes("password"))) {
    const passwordForm = document.querySelector('form[action$="/settings/password"]');
    const field = passwordForm && passwordForm.querySelector("input");
    if (field) field.focus();
  }
})();
