(function () {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog) return;
  const messageEl = document.getElementById("confirm-dialog-message");
  const cancelBtn = document.getElementById("confirm-dialog-cancel");
  const okBtn = document.getElementById("confirm-dialog-ok");
  if (!messageEl || !cancelBtn || !okBtn) return;
  if (typeof dialog.showModal !== "function" ||
      typeof HTMLFormElement.prototype.requestSubmit !== "function") return;

  let pending = null;
  let approved = null;

  function confirmMessage(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirm) ||
      (form && form.dataset && form.dataset.confirm) || "";
  }

  function confirmLabel(form, submitter) {
    return (submitter && submitter.dataset && submitter.dataset.confirmLabel) ||
      (form && form.dataset && form.dataset.confirmLabel) || "";
  }

  document.addEventListener("submit", function (event) {
    const form = event.target;
    const submitter = event.submitter || null;
    if (approved && approved.form === form && approved.submitter === submitter) return;
    const message = confirmMessage(form, submitter);
    if (!message) return;
    event.preventDefault();
    if (dialog.open) return;
    pending = { form: form, submitter: submitter, trigger: submitter || document.activeElement };
    messageEl.textContent = message;
    okBtn.textContent = confirmLabel(form, submitter) || "Confirm";
    dialog.returnValue = "";
    dialog.showModal();
    cancelBtn.focus();
  });

  cancelBtn.addEventListener("click", function () { dialog.close("cancel"); });
  okBtn.addEventListener("click", function () { dialog.close("confirm"); });
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) dialog.close("cancel");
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
