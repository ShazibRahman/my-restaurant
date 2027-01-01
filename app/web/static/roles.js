(function () {
  const dialog = document.getElementById("role-dialog");
  const form = document.getElementById("role-dialog-form");
  if (!dialog || !form) return;
  const builder = form.querySelector("[data-permission-builder]");
  const title = document.getElementById("role-dialog-title");
  const subtitle = document.getElementById("role-dialog-subtitle");
  const saveButton = document.getElementById("role-dialog-save");
  const nameInput = document.getElementById("role-dialog-name");
  const descriptionInput = document.getElementById("role-dialog-description");
  const summary = form.querySelector("[data-permission-summary]");
  const roleError = document.getElementById("role-dialog-error");
  let activeTrigger = null;
  if (!builder || !title || !subtitle || !saveButton || !nameInput || !descriptionInput || !summary) return;

  const ICONS = {
    orders: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3h12v18l-3-2-3 2-3-2-3 2V3z"/><path d="M9 8h6M9 12h6"/></svg>',
    reports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>',
    menu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.5A2.5 2.5 0 016.5 3H20v16H6.5A2.5 2.5 0 004 21.5v-16z"/><path d="M4 19a2.5 2.5 0 012.5-2.5H20"/></svg>',
    tables: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16M15 4v16"/></svg>',
    settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h7M15 18h5"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="13" cy="18" r="2"/></svg>',
    users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75"/></svg>',
    default: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v4l2.5 1.5"/></svg>',
  };
  const CHEVRON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>';
  let catalogPromise = null;
  let openSequence = 0;

  function clearRoleError() {
    builder.removeAttribute("aria-invalid");
    if (!roleError) return;
    roleError.hidden = true;
    roleError.textContent = "";
  }

  function updateBuilderSummary() {
    const inputs = Array.from(builder.querySelectorAll('input[name="permissions"]'));
    const checked = inputs.filter(function (input) { return input.checked; }).length;
    summary.textContent = inputs.length
      ? checked + " of " + inputs.length + " permissions selected"
      : "";
  }

  function buildModule(module, selected) {
    const section = document.createElement("section");
    section.className = "permission-module";
    section.dataset.module = module.id;

    const head = document.createElement("div");
    head.className = "permission-module-head";

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "permission-module-toggle";
    toggle.setAttribute("aria-expanded", "false");

    const icon = document.createElement("span");
    icon.className = "permission-module-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.innerHTML = ICONS[module.icon] || ICONS.default;

    const name = document.createElement("span");
    name.className = "permission-module-name";
    name.textContent = module.name;

    const count = document.createElement("span");
    count.className = "permission-count";

    const chevron = document.createElement("span");
    chevron.className = "permission-chevron";
    chevron.setAttribute("aria-hidden", "true");
    chevron.innerHTML = CHEVRON;

    toggle.appendChild(icon);
    toggle.appendChild(name);
    toggle.appendChild(count);
    toggle.appendChild(chevron);

    const selectAllLabel = document.createElement("label");
    selectAllLabel.className = "permission-select-all";
    const selectAll = document.createElement("input");
    selectAll.type = "checkbox";
    selectAll.setAttribute("aria-label", "Select all " + module.name + " permissions");
    const allText = document.createElement("span");
    allText.textContent = "All";
    selectAllLabel.appendChild(selectAll);
    selectAllLabel.appendChild(allText);

    head.appendChild(toggle);
    head.appendChild(selectAllLabel);

    const body = document.createElement("div");
    body.className = "permission-module-body";
    const inner = document.createElement("div");
    inner.className = "permission-module-inner";
    const grid = document.createElement("div");
    grid.className = "permission-grid";

    const inputs = [];
    let viewInput = null;
    module.permissions.forEach(function (permission) {
      const label = document.createElement("label");
      label.className = "permission-option";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.name = "permissions";
      input.value = permission.id;
      input.checked = selected.has(permission.id);
      const text = document.createElement("span");
      text.textContent = permission.name;
      label.appendChild(input);
      label.appendChild(text);
      grid.appendChild(label);
      inputs.push(input);
      if (permission.id === module.id + ":view") viewInput = input;
    });
    inner.appendChild(grid);
    body.appendChild(inner);
    section.appendChild(head);
    section.appendChild(body);

    function updateState() {
      const checked = inputs.filter(function (input) { return input.checked; });
      count.textContent = checked.length + "/" + inputs.length + " selected";
      selectAll.checked = checked.length === inputs.length && inputs.length > 0;
      selectAll.indeterminate = checked.length > 0 && checked.length < inputs.length;
      section.classList.toggle("has-selection", checked.length > 0);
      updateBuilderSummary();
      return checked.length;
    }

    function setOpen(open) {
      section.classList.toggle("is-open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      body.inert = !open;
    }

    toggle.addEventListener("click", function () {
      setOpen(!section.classList.contains("is-open"));
    });

    selectAll.addEventListener("change", function () {
      const checked = selectAll.checked;
      inputs.forEach(function (input) { input.checked = checked; });
      updateState();
    });

    inputs.forEach(function (input) {
      input.addEventListener("change", function () {
        clearRoleError();
        if (input.checked && input !== viewInput && viewInput) {
          viewInput.checked = true;
        }
        if (!input.checked && input === viewInput) {
          inputs.forEach(function (other) {
            if (other !== viewInput) other.checked = false;
          });
        }
        updateState();
      });
    });
    selectAll.addEventListener("change", clearRoleError);

    updateState();
    // Keep the modal minimal: selected modules start collapsed; expand only what you edit.
    setOpen(false);
    return section;
  }

  function loadCatalog(url) {
    if (!catalogPromise) {
      catalogPromise = fetch(url, {
        credentials: "same-origin",
        headers: {"Accept": "application/json"},
      }).then(function (response) {
        if (!response.ok) throw new Error("Permission catalog unavailable");
        return response.json();
      }).then(function (payload) {
        return Array.isArray(payload.modules) ? payload.modules : [];
      });
    }
    return catalogPromise;
  }

  function closeDialog() {
    const trigger = activeTrigger;
    activeTrigger = null;
    if (typeof dialog.close === "function") dialog.close();
    else {
      dialog.removeAttribute("open");
      dialog.dispatchEvent(new Event("close"));
    }
    if (trigger && trigger.isConnected) {
      try { trigger.focus({preventScroll: true}); } catch (e) { trigger.focus(); }
    }
  }

  function openRoleDialog(creating, button) {
    const sequence = ++openSequence;
    activeTrigger = button || document.activeElement;
    form.action = creating ? form.dataset.createAction : button.dataset.roleAction;
    title.textContent = creating ? "Create role" : "Edit role";
    subtitle.textContent = creating
      ? "Name the role and choose what staff can do."
      : "Update this role's name and permissions.";
    saveButton.textContent = creating ? "Create role" : "Save role";
    nameInput.value = creating ? "" : (button.dataset.roleName || "");
    descriptionInput.value = creating ? "" : (button.dataset.roleDescription || "");
    const selected = new Set(
      (creating ? "" : (button.dataset.rolePermissions || "")).split(/\s+/).filter(Boolean)
    );
    clearRoleError();
    builder.classList.remove("permission-builder-error");
    builder.removeAttribute("role");
    builder.textContent = "";
    const loading = document.createElement("div");
    loading.className = "permission-builder-loading";
    loading.setAttribute("role", "status");
    loading.textContent = "Loading permissions…";
    builder.appendChild(loading);
    summary.textContent = "";
    saveButton.disabled = true;
    loadCatalog(form.dataset.permissionsUrl).then(function (modules) {
      if (sequence !== openSequence) return;
      builder.textContent = "";
      builder.removeAttribute("role");
      const list = document.createElement("div");
      list.className = "permission-accordion";
      modules.forEach(function (module) {
        list.appendChild(buildModule(module, selected));
      });
      builder.appendChild(list);
      updateBuilderSummary();
      saveButton.disabled = false;
    }).catch(function () {
      catalogPromise = null;
      if (sequence !== openSequence) return;
      builder.textContent = "Could not load permissions. Close and reopen to try again.";
      builder.classList.add("permission-builder-error");
      builder.setAttribute("role", "alert");
    });
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    nameInput.focus();
  }

  form.addEventListener("submit", function (event) {
    if (saveButton.disabled) {
      event.preventDefault();
      return;
    }
    const checked = builder.querySelectorAll('input[name="permissions"]:checked');
    if (!checked.length) {
      event.preventDefault();
      if (roleError) {
        roleError.textContent = "Select at least one permission for this role.";
        roleError.hidden = false;
        try { roleError.focus({preventScroll: true}); } catch (e) { roleError.focus(); }
        roleError.scrollIntoView({block: "nearest"});
      }
      builder.setAttribute("aria-invalid", "true");
      return;
    }
    builder.removeAttribute("aria-invalid");
    clearRoleError();
  });

  document.querySelectorAll("[data-role-create]").forEach(function (button) {
    button.addEventListener("click", function () { openRoleDialog(true, button); });
  });
  document.querySelectorAll("[data-role-edit]").forEach(function (button) {
    button.addEventListener("click", function () { openRoleDialog(false, button); });
  });
  dialog.querySelectorAll("[data-role-dialog-close]").forEach(function (button) {
    button.addEventListener("click", closeDialog);
  });
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) closeDialog();
  });
  dialog.addEventListener("cancel", function (event) {
    event.preventDefault();
    closeDialog();
  });
  dialog.addEventListener("close", function () {
    activeTrigger = null;
  });
})();
