(function () {
  document.querySelectorAll("[data-order-edit-form]").forEach(function (form) {
    const reason = form.querySelector('[name="reason"]');
    const error = form.querySelector("#order-change-error");
    const clearReasonError = function () {
      if (!reason || !error) return true;
      const valid = reason.value.trim().length > 0;
      reason.setAttribute("aria-invalid", valid ? "false" : "true");
      error.hidden = valid;
      return valid;
    };
    if (reason) reason.addEventListener("input", clearReasonError);
    form.addEventListener("submit", function (event) {
      if (form.dataset.orderConfirmApproved === "1") {
        delete form.dataset.orderConfirmApproved;
        event.stopImmediatePropagation();
        return;
      }
      if (!clearReasonError()) {
        event.preventDefault();
        event.stopImmediatePropagation();
        reason.focus();
        return;
      }
      const submitter = event.submitter || null;
      const action = submitter
        ? (submitter.getAttribute("formaction") || form.getAttribute("action") || "")
        : (form.getAttribute("action") || "");
      let invalidField = null;
      if (action.endsWith("/add")) {
        const item = form.querySelector('[name="add_item_id"]');
        const qty = form.querySelector('[name="add_qty"]');
        if (item && !item.value) invalidField = item;
        else if (qty && !qty.checkValidity()) invalidField = qty;
      } else if (!action.includes("/delete")) {
        invalidField = Array.from(form.querySelectorAll('input[name^="item_"]')).find(function (input) {
          return !input.checkValidity();
        }) || null;
      }
      if (invalidField) {
        event.preventDefault();
        event.stopImmediatePropagation();
        invalidField.focus();
        invalidField.reportValidity();
        return;
      }
      const message = (submitter && submitter.dataset && submitter.dataset.confirm) || "";
      if (message) {
        event.preventDefault();
        event.stopImmediatePropagation();
        const confirm = typeof confirmAction === "function" ? confirmAction : null;
        if (!confirm) return;
        confirm(message, {
          title: (submitter.dataset && submitter.dataset.confirmTitle) || "Please confirm",
          label: (submitter.dataset && submitter.dataset.confirmLabel) || "Confirm",
          tone: (submitter.dataset && submitter.dataset.confirmTone) || "danger",
        }).then(function (ok) {
          if (!ok) return;
          form.dataset.orderConfirmApproved = "1";
          try {
            if (typeof globalThis.submitFormWith === "function") {
              globalThis.submitFormWith(form, submitter);
            } else if (typeof form.requestSubmit === "function") {
              if (submitter) form.requestSubmit(submitter);
              else form.requestSubmit();
            }
          } finally {
            delete form.dataset.orderConfirmApproved;
          }
        });
      }
    });
  });
})();
