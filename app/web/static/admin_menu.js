(function () {
  let activeDialog = null;
  let activeTrigger = null;
  let activeKey = "";
  let dirty = false;
  let saving = false;
  let photoReadToken = 0;
  let fieldErrorSeq = 0;

  function getDialog(id) {
    return id ? document.getElementById(id) : null;
  }

  function photoParts(dialog) {
    return {
      input: dialog.querySelector("[data-photo-input]"),
      preview: dialog.querySelector("[data-photo-preview]"),
      empty: dialog.querySelector("[data-photo-preview-empty]"),
      remove: dialog.querySelector("[data-photo-remove]"),
    };
  }

  function syncPhotoPreview(dialog) {
    const parts = photoParts(dialog);
    if (!parts.preview) return;
    const hasOriginal = Boolean(parts.preview.dataset.originalSrc);
    const removed = Boolean(parts.remove && parts.remove.checked);
    if (hasOriginal && !removed) {
      parts.preview.src = parts.preview.dataset.originalSrc;
      parts.preview.alt = parts.preview.dataset.originalAlt || "";
      parts.preview.hidden = false;
      if (parts.empty) parts.empty.hidden = true;
    } else {
      parts.preview.removeAttribute("src");
      parts.preview.alt = "";
      parts.preview.hidden = true;
      if (parts.empty) parts.empty.hidden = false;
    }
  }

  function updatePhotoClear(dialog, visible) {
    const clear = dialog.querySelector("[data-photo-clear]");
    if (clear) clear.hidden = !visible;
  }

  function restorePhoto(dialog) {
    photoReadToken += 1;
    const parts = photoParts(dialog);
    if (parts.input) parts.input.value = "";
    if (parts.remove) parts.remove.checked = false;
    updatePhotoClear(dialog, false);
    syncPhotoPreview(dialog);
  }

  function previewSelectedFile(dialog) {
    const parts = photoParts(dialog);
    const file = parts.input && parts.input.files && parts.input.files[0];
    if (!file) {
      updatePhotoClear(dialog, false);
      syncPhotoPreview(dialog);
      return;
    }
    if (parts.remove) parts.remove.checked = false;
    updatePhotoClear(dialog, true);
    const token = ++photoReadToken;
    const reader = new FileReader();
    reader.onload = function () {
      if (token !== photoReadToken || !parts.input || !parts.input.files || !parts.input.files[0]) return;
      if (!parts.preview) return;
      parts.preview.src = reader.result;
      parts.preview.alt = "Selected photo preview";
      parts.preview.hidden = false;
      if (parts.empty) parts.empty.hidden = true;
    };
    reader.readAsDataURL(file);
  }

  function handlePhotoRemove(dialog) {
    const parts = photoParts(dialog);
    if (!parts.remove || !parts.remove.checked) {
      syncPhotoPreview(dialog);
      return;
    }
    photoReadToken += 1;
    if (parts.input) parts.input.value = "";
    updatePhotoClear(dialog, false);
    syncPhotoPreview(dialog);
  }

  function clearSelectedPhoto(dialog) {
    photoReadToken += 1;
    const parts = photoParts(dialog);
    if (parts.input) parts.input.value = "";
    updatePhotoClear(dialog, false);
    syncPhotoPreview(dialog);
  }

  function hideError(dialog) {
    const error = dialog.querySelector(".menu-dialog-error");
    if (!error) return;
    error.hidden = true;
    error.textContent = "";
  }

  function showError(dialog, message) {
    const error = dialog.querySelector(".menu-dialog-error");
    if (!error) return;
    error.textContent = message || "Could not save changes. Please try again.";
    error.hidden = false;
    const body = dialog.querySelector(".menu-dialog-body");
    if (body) body.scrollTop = 0;
  }

  function clearFieldError(input) {
    if (!input) return;
    input.removeAttribute("aria-invalid");
    const errorId = input.dataset.fieldErrorId;
    if (!errorId) return;
    const described = (input.getAttribute("aria-describedby") || "")
      .split(/\s+/).filter(function (id) { return id && id !== errorId; });
    if (described.length) input.setAttribute("aria-describedby", described.join(" "));
    else input.removeAttribute("aria-describedby");
    const error = document.getElementById(errorId);
    if (error) error.remove();
    delete input.dataset.fieldErrorId;
  }

  function clearFieldErrors(form) {
    if (!form) return;
    form.querySelectorAll('[aria-invalid="true"]').forEach(clearFieldError);
  }

  function showFieldError(input) {
    if (!input) return;
    let errorId = input.dataset.fieldErrorId;
    if (!errorId) {
      fieldErrorSeq += 1;
      errorId = "menu-field-error-" + fieldErrorSeq;
      input.dataset.fieldErrorId = errorId;
      const described = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      if (!described.includes(errorId)) described.push(errorId);
      input.setAttribute("aria-describedby", described.join(" "));
    }
    input.setAttribute("aria-invalid", "true");
    let error = document.getElementById(errorId);
    if (!error) {
      error = document.createElement("span");
      error.className = "error-text field-error";
      error.id = errorId;
      const wrap = input.closest(".field") || input.closest(".photo-controls") || input.parentElement;
      if (wrap) wrap.appendChild(error);
    }
    error.textContent = input.validationMessage || "Check this field and try again.";
  }

  function resetSaveButton(dialog) {
    const button = dialog.querySelector("[data-menu-save]");
    if (!button) return;
    if (!button.dataset.defaultLabel) button.dataset.defaultLabel = button.textContent.trim();
    button.textContent = button.dataset.defaultLabel;
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }

  function resetDialog(dialog) {
    const form = dialog.querySelector("[data-menu-modal-form]");
    if (form) {
      form.reset();
      form.classList.remove("was-validated");
      clearFieldErrors(form);
    }
    restorePhoto(dialog);
    hideError(dialog);
    resetSaveButton(dialog);
  }

  function openDialog(dialog, trigger) {
    if (!dialog || activeDialog) return;
    resetDialog(dialog);
    activeDialog = dialog;
    activeTrigger = trigger || document.activeElement;
    activeKey = trigger && trigger.dataset ? (trigger.dataset.menuFocusKey || "") : "";
    dirty = false;
    saving = false;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    const firstField = dialog.querySelector('input:not([type="hidden"]):not([disabled]), select, textarea');
    if (firstField) {
      try { firstField.focus({preventScroll: true}); } catch (e) { firstField.focus(); }
    }
  }

  function closeDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.close === "function") dialog.close();
    else {
      dialog.removeAttribute("open");
      handleClosed(dialog);
    }
  }

  function handleClosed(dialog) {
    if (dialog !== activeDialog) return;
    const trigger = activeTrigger;
    dirty = false;
    saving = false;
    resetDialog(dialog);
    activeDialog = null;
    activeTrigger = null;
    activeKey = "";
    if (trigger && trigger.isConnected) {
      try { trigger.focus({preventScroll: true}); } catch (e) { trigger.focus(); }
    }
  }

  async function requestClose(dialog) {
    if (!dialog || dialog !== activeDialog || saving) return;
    if (!dirty) {
      closeDialog(dialog);
      return;
    }
    let discard = true;
    if (typeof globalThis.confirmAction === "function") {
      discard = await globalThis.confirmAction(
        "You have unsaved changes. Discard them?",
        { title: "Discard changes?", label: "Discard changes" }
      );
    }
    if (!discard || dialog !== activeDialog) return;
    dirty = false;
    closeDialog(dialog);
  }

  function findFocusTarget(key) {
    if (!key) return null;
    const targets = document.querySelectorAll("[data-menu-focus-key]");
    for (let i = 0; i < targets.length; i += 1) {
      if (targets[i].dataset.menuFocusKey === key) return targets[i];
    }
    return null;
  }

  function syncUrlFromResponse(response) {
    try {
      const url = new URL(response.url, window.location.href);
      if (url.origin === window.location.origin && url.pathname === window.location.pathname) {
        window.history.replaceState(null, "", url.pathname + url.search);
      }
    } catch (e) {}
  }

  document.addEventListener("click", function (event) {
    const target = event.target;
    if (!target || !target.closest) return;

    const openTrigger = target.closest("[data-menu-modal-open]");
    if (openTrigger) {
      event.preventDefault();
      openDialog(getDialog(openTrigger.dataset.menuModalOpen), openTrigger);
      return;
    }

    const closeTrigger = target.closest("[data-menu-modal-close]");
    if (closeTrigger) {
      const dialog = closeTrigger.closest("[data-menu-dialog]");
      if (dialog) {
        event.preventDefault();
        requestClose(dialog);
      }
      return;
    }

    const clearPhoto = target.closest("[data-photo-clear]");
    if (clearPhoto) {
      const dialog = clearPhoto.closest("[data-menu-dialog]");
      if (dialog) {
        event.preventDefault();
        dirty = true;
        hideError(dialog);
        clearSelectedPhoto(dialog);
      }
      return;
    }

    if (target.matches && target.matches("[data-menu-dialog]")) {
      requestClose(target);
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || !activeDialog) return;
    const confirm = document.getElementById("confirm-dialog");
    if (confirm && confirm.open) return;
    event.preventDefault();
    event.stopPropagation();
    requestClose(activeDialog);
  }, true);

  document.addEventListener("cancel", function (event) {
    const dialog = event.target;
    if (!dialog || !dialog.matches || !dialog.matches("[data-menu-dialog]")) return;
    event.preventDefault();
    requestClose(dialog);
  }, true);

  document.addEventListener("close", function (event) {
    const dialog = event.target;
    if (!dialog || !dialog.matches || !dialog.matches("[data-menu-dialog]")) return;
    handleClosed(dialog);
  }, true);

  function handleFieldChange(event) {
    const target = event.target;
    const dialog = target && target.closest ? target.closest("[data-menu-dialog]") : null;
    if (!dialog || dialog !== activeDialog) return;
    dirty = true;
    hideError(dialog);
    if (target.matches && target.matches(".input, select, textarea")) clearFieldError(target);
    if (event.type !== "change") return;
    if (target.matches("[data-photo-input]")) previewSelectedFile(dialog);
    if (target.matches("[data-photo-remove]")) handlePhotoRemove(dialog);
  }
  document.addEventListener("input", handleFieldChange);
  document.addEventListener("change", handleFieldChange);

  document.addEventListener("submit", async function (event) {
    const form = event.target;
    if (!form || !form.matches || !form.matches("[data-menu-modal-form]")) return;
    event.preventDefault();
    const dialog = form.closest("[data-menu-dialog]");
    if (!dialog || saving) return;
    hideError(dialog);
    clearFieldErrors(form);
    form.classList.add("was-validated");
    if (!form.checkValidity()) {
      const invalidFields = Array.from(form.querySelectorAll(":invalid"));
      invalidFields.forEach(showFieldError);
      const firstInvalid = invalidFields[0];
      showError(dialog, "Check the highlighted fields and try again.");
      if (firstInvalid) {
        try { firstInvalid.focus({preventScroll: false}); } catch (e) { firstInvalid.focus(); }
      }
      return;
    }
    const saveButton = form.querySelector("[data-menu-save]");
    saving = true;
    if (saveButton) {
      saveButton.disabled = true;
      saveButton.setAttribute("aria-busy", "true");
      saveButton.textContent = "Saving…";
    }
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        credentials: "same-origin",
        headers: { "Accept": "text/html" },
      });
      const text = await response.text();
      let doc = null;
      try { doc = new DOMParser().parseFromString(text, "text/html"); } catch (e) {}
      const serverErrorFlash = doc && doc.querySelector("#admin-main > .flash.err");
      if (!response.ok || serverErrorFlash) {
        let message = serverErrorFlash ? serverErrorFlash.textContent.trim() : "";
        if (!message) {
          const parsedText = doc && doc.body ? doc.body.textContent.trim() : "";
          message = parsedText || text.trim() || "Could not save changes. Please try again.";
        }
        showError(dialog, message);
        return;
      }
      const freshMain = doc && doc.getElementById("admin-main");
      if (!freshMain) {
        window.location.assign(response.url || form.action);
        return;
      }
      const key = activeKey || (activeTrigger && activeTrigger.dataset.menuFocusKey) || "";
      dirty = false;
      if (dialog.open) closeDialog(dialog);
      const oldMain = document.getElementById("admin-main");
      if (oldMain) oldMain.replaceWith(freshMain);
      syncUrlFromResponse(response);
      activeDialog = null;
      activeTrigger = null;
      activeKey = "";
      const nextTrigger = findFocusTarget(key);
      if (nextTrigger) {
        try { nextTrigger.focus({preventScroll: true}); } catch (e) { nextTrigger.focus(); }
      } else {
        const heading = document.querySelector("#admin-main h1");
        if (heading) {
          heading.setAttribute("tabindex", "-1");
          try { heading.focus({preventScroll: true}); } catch (e) { heading.focus(); }
        }
      }
    } catch (error) {
      if (dialog.isConnected) {
        showError(dialog, "Could not save changes. Check your connection and try again.");
      }
    } finally {
      saving = false;
      if (dialog.isConnected) resetSaveButton(dialog);
    }
  });
})();
