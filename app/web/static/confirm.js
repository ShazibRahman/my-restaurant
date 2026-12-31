(function () {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return;
  const titleEl = document.getElementById("confirm-dialog-title");
  const messageEl = document.getElementById("confirm-dialog-message");
  const cancelBtn = document.getElementById("confirm-dialog-cancel");
  const okBtn = document.getElementById("confirm-dialog-ok");
  if (!titleEl || !messageEl || !cancelBtn || !okBtn) return;
  if (typeof dialog.showModal !== "function" ||
      typeof HTMLFormElement.prototype.requestSubmit !== "function") return;

  let pending = null;
  let approved = null;
  let confirmResolver = null;

  function confirmMessage(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirm) ||
      (form && form.dataset && form.dataset.confirm) || "";
  }

  function confirmLabel(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirmLabel) ||
      (form && form.dataset && form.dataset.confirmLabel) || "";
  }

  function openConfirm(title, message, label) {
    titleEl.textContent = title || "Please confirm";
    messageEl.textContent = message || "";
    okBtn.textContent = label || "Confirm";
    dialog.returnValue = "";
    dialog.showModal();
    cancelBtn.focus();
  }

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
        options.label || "Discard changes"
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
    pending = { form: form, submitter: submitter, trigger: submitter || document.activeElement };
    openConfirm("Please confirm", message, confirmLabel(form, submitter) || "Confirm");
  });

  cancelBtn.addEventListener("click", function () {
    dialog.close("cancel");
    resolveConfirm(false);
  });
  okBtn.addEventListener("click", function () {
    dialog.close("confirm");
    resolveConfirm(true);
  });
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) {
      dialog.close("cancel");
      resolveConfirm(false);
    }
  });
  dialog.addEventListener("cancel", function () {
    resolveConfirm(false);
  });
  dialog.addEventListener("close", function () {
    const action = pending;
    pending = null;
    if (dialog.returnValue === "confirm" && action) {
      approved = { form: action.form, submitter: action.submitter };
      try {
        if (action.submitter) action.form.requestSubmit(action.submitter);
        else action.form.requestSubmit();
      } finally {
        approved = null;
      }
    } else if (action && action.trigger && action.trigger.isConnected) {
      action.trigger.focus();
    }
  });
})();
