(function () {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return;
  const titleEl = document.getElementById("confirm-dialog-title");
  const messageEl = document.getElementById("confirm-dialog-message");
  const cancelBtn = document.getElementById("confirm-dialog-cancel");
  const okBtn = document.getElementById("confirm-dialog-ok");
  if (!titleEl || !messageEl || !cancelBtn || !okBtn) return;
  const card = dialog.querySelector(".confirm-card");

  let pending = null;
  let approved = null;
  let confirmResolver = null;
  let opener = null;

  function confirmMessage(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirm) ||
      (form && form.dataset && form.dataset.confirm) || "";
  }

  function confirmLabel(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirmLabel) ||
      (form && form.dataset && form.dataset.confirmLabel) || "";
  }

  function confirmTitle(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirmTitle) ||
      (form && form.dataset && form.dataset.confirmTitle) || "Please confirm";
  }

  function confirmTone(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirmTone) ||
      (form && form.dataset && form.dataset.confirmTone) || "danger";
  }

  function openConfirm(title, message, label, tone) {
    opener = document.activeElement;
    titleEl.textContent = title || "Please confirm";
    messageEl.textContent = message || "";
    okBtn.textContent = label || "Confirm";
    if (card) card.dataset.tone = tone || "danger";
    okBtn.className = tone === "neutral" ? "btn" : "btn btn-danger";
    dialog.returnValue = "";
    if (typeof dialog.showModal === "function") {
      dialog.classList.remove("is-fallback");
      dialog.showModal();
    } else {
      dialog.classList.add("is-fallback");
      dialog.setAttribute("open", "");
    }
    cancelBtn.focus();
  }

  function closeDialog(value) {
    dialog.returnValue = value;
    if (typeof dialog.close === "function") {
      dialog.close(value);
    } else {
      dialog.removeAttribute("open");
      dialog.classList.remove("is-fallback");
      dialog.dispatchEvent(new Event("close"));
    }
  }

  function submitWith(form, submitter) {
    if (typeof form.requestSubmit === "function") {
      if (submitter) form.requestSubmit(submitter);
      else form.requestSubmit();
      return;
    }
    const originalAction = form.getAttribute("action");
    const originalMethod = form.getAttribute("method");
    const extras = [];
    const action = submitter && (submitter.getAttribute("formaction") || submitter.formAction);
    if (submitter && action) form.setAttribute("action", action);
    const method = submitter && (submitter.getAttribute("formmethod") || submitter.formMethod);
    if (submitter && method) form.setAttribute("method", method);
    if (submitter && submitter.name) {
      const hidden = document.createElement("input");
      hidden.type = "hidden";
      hidden.name = submitter.name;
      hidden.value = submitter.value;
      form.appendChild(hidden);
      extras.push(hidden);
    }
    try {
      form.submit();
    } finally {
      extras.forEach(function (el) { el.remove(); });
      if (originalAction !== null) form.setAttribute("action", originalAction);
      else form.removeAttribute("action");
      if (originalMethod !== null) form.setAttribute("method", originalMethod);
      else form.removeAttribute("method");
    }
  }
  globalThis.submitFormWith = submitWith;

  function resolveConfirm(value) {
    if (!confirmResolver) return;
    const resolve = confirmResolver;
    confirmResolver = null;
    resolve(value);
  }

  function confirmAction(message, options) {
    options = options || {};
    if (dialog.open) return Promise.resolve(false);
    return new Promise(function (resolve) {
      confirmResolver = resolve;
      openConfirm(
        options.title || "Discard changes?",
        message,
        options.label || "Discard changes",
        options.tone || "neutral"
      );
    });
  }
  globalThis.confirmAction = confirmAction;

  document.addEventListener("submit", function (event) {
    const form = event.target;
    const submitter = event.submitter || null;
    if (approved && approved.form === form && approved.submitter === submitter) return;
    const message = confirmMessage(form, submitter);
    if (!message) return;
    event.preventDefault();
    if (dialog.open) return;
    pending = { form: form, submitter: submitter };
    openConfirm(
      confirmTitle(form, submitter), message,
      confirmLabel(form, submitter) || "Confirm", confirmTone(form, submitter)
    );
  });

  cancelBtn.addEventListener("click", function () {
    closeDialog("cancel");
  });
  okBtn.addEventListener("click", function () {
    closeDialog("confirm");
  });
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) closeDialog("cancel");
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && dialog.open && typeof dialog.showModal !== "function") {
      closeDialog("cancel");
    }
  });
  dialog.addEventListener("cancel", function (event) {
    event.preventDefault();
    closeDialog("cancel");
  });
  dialog.addEventListener("close", function () {
    const action = pending;
    pending = null;
    const value = dialog.returnValue;
    if (value === "confirm" && action) {
      approved = { form: action.form, submitter: action.submitter };
      try {
        submitWith(action.form, action.submitter);
      } finally {
        approved = null;
      }
    }
    resolveConfirm(value === "confirm");
    const trigger = opener;
    opener = null;
    if (trigger && trigger.isConnected) {
      try { trigger.focus({preventScroll: true}); } catch (e) { trigger.focus(); }
    }
  });
})();
