// FaturaLens website: small progressive enhancements. Every page works without this file.
(() => {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------------------------------------------------------------- clickable rows
  document.addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-href]");
    if (!row || event.target.closest("a, button, input, select, textarea, label")) return;
    if (event.metaKey || event.ctrlKey) {
      window.open(row.dataset.href, "_blank");
    } else {
      window.location.href = row.dataset.href;
    }
  });

  // ---------------------------------------------------------------- document marks
  const viewer = document.querySelector("[data-viewer]");
  if (viewer) {
    const toggle = viewer.querySelector("[data-toggle-marks]");
    toggle?.addEventListener("change", () => viewer.classList.toggle("marks-off", !toggle.checked));

    const focusField = (field) => {
      const marks = viewer.querySelectorAll(".mark");
      marks.forEach((m) => m.classList.toggle("is-active", m.dataset.field === field));
      const first = viewer.querySelector(`.mark[data-field="${CSS.escape(field)}"]`);
      if (!first) return;
      if (toggle && !toggle.checked) {
        toggle.checked = true;
        viewer.classList.remove("marks-off");
      }
      first.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center" });
    };

    document.addEventListener("click", (event) => {
      const target = event.target.closest("[data-field-target]");
      if (!target || event.target.closest("input, button, textarea, a")) return;
      focusField(target.dataset.fieldTarget);
    });
    document.addEventListener("focusin", (event) => {
      const row = event.target.closest("[data-field-target]");
      if (row && event.target.matches("input")) focusField(row.dataset.fieldTarget);
    });
  }

  // ---------------------------------------------------------------- review decision
  document.querySelectorAll("[data-decision]").forEach((form) => {
    const approve = form.querySelector("[data-approve] span");
    const summary = form.querySelector("[data-changes]");
    const fields = [...form.querySelectorAll(".js-field")];

    const refresh = () => {
      let changed = 0;
      fields.forEach((input) => {
        const dirty = input.value.trim() !== input.defaultValue.trim();
        input.closest("tr")?.classList.toggle("is-changed", dirty);
        if (dirty) changed += 1;
      });
      if (approve) approve.textContent = changed ? "Aprovar com correções" : "Aprovar";
      if (summary) {
        summary.textContent = changed === 0 ? "" : changed === 1 ? "1 campo alterado" : `${changed} campos alterados`;
      }
    };
    form.addEventListener("input", refresh);

    form.addEventListener("click", (event) => {
      const button = event.target.closest("[data-fill]");
      if (!button) return;
      const input = form.querySelector(`#${CSS.escape(button.dataset.for)}`);
      if (!input) return;
      input.value = button.dataset.fill;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    });

    // Enter in a field must not approve the invoice by accident
    form.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target.matches("input.js-field")) event.preventDefault();
    });

    form.addEventListener("submit", (event) => {
      const message = event.submitter?.dataset.confirm;
      if (message && !window.confirm(message)) {
        event.preventDefault();
        return;
      }
      form.querySelectorAll("button[type=submit]").forEach((b) => {
        if (b !== event.submitter) b.disabled = true;
      });
    });
  });

  // ---------------------------------------------------------------- upload
  const dropzone = document.querySelector("[data-dropzone]");
  if (dropzone) {
    const input = dropzone.querySelector("input[type=file]");
    const list = document.querySelector("[data-chosen]");
    const submit = document.querySelector("[data-submit]");
    const label = submit?.querySelector("span");
    const size = (bytes) =>
      bytes < 1024 * 1024
        ? `${Math.max(1, Math.round(bytes / 1024))} KB`
        : `${(bytes / 1024 / 1024).toFixed(1).replace(".", ",")} MB`;

    const show = () => {
      const files = [...input.files];
      list.replaceChildren(
        ...files.map((file) => {
          const li = document.createElement("li");
          const name = document.createElement("span");
          name.textContent = file.name;
          const meta = document.createElement("small");
          meta.textContent = size(file.size);
          li.append(name, meta);
          return li;
        }),
      );
      list.hidden = files.length === 0;
      if (submit) submit.disabled = files.length === 0;
      if (label) {
        label.textContent =
          files.length === 0 ? "Carregar" : files.length === 1 ? "Carregar 1 fatura" : `Carregar ${files.length} faturas`;
      }
    };

    ["dragenter", "dragover"].forEach((type) =>
      dropzone.addEventListener(type, (event) => {
        event.preventDefault();
        dropzone.classList.add("is-over");
      }),
    );
    ["dragleave", "drop"].forEach((type) =>
      dropzone.addEventListener(type, () => dropzone.classList.remove("is-over")),
    );
    dropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      if (event.dataTransfer?.files.length) {
        input.files = event.dataTransfer.files;
        show();
      }
    });
    input.addEventListener("change", show);
    document.querySelector("[data-upload]")?.addEventListener("submit", () => {
      if (submit) {
        submit.disabled = true;
        if (label) label.textContent = "A carregar…";
      }
    });
    show();
  }

  // ---------------------------------------------------------------- live status
  const SPRITE = (name) =>
    `<svg class="icon${name === "spinner" ? " icon--spin" : ""}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const escapeHtml = (text) =>
    String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  const poll = (ids, onUpdate, delay = 2000) => {
    let stopped = false;
    let failures = 0;
    const tick = async () => {
      if (stopped) return;
      try {
        const response = await fetch(`/estado.json?ids=${encodeURIComponent(ids)}`, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
        });
        if (!response.ok) throw new Error(String(response.status));
        const { items } = await response.json();
        failures = 0;
        if (onUpdate(items)) {
          stopped = true;
          return;
        }
      } catch {
        failures += 1;
        if (failures > 5) return;
      }
      window.setTimeout(tick, document.hidden ? delay * 3 : delay);
    };
    window.setTimeout(tick, delay);
  };

  document.querySelectorAll("[data-poll]").forEach((panel) => {
    const summary = panel.querySelector("[data-poll-summary]");
    poll(panel.dataset.ids, (items) => {
      items.forEach((item) => {
        const row = panel.querySelector(`[data-row-id="${item.id}"]`);
        if (!row) return;
        const set = (col, value) => {
          const cell = row.querySelector(`[data-col="${col}"]`);
          if (cell && value) cell.textContent = value;
        };
        set("supplier", item.supplier);
        set("number", item.number);
        set("total", item.total);
        const status = row.querySelector('[data-col="status"]');
        if (status) {
          status.innerHTML = `<span class="badge badge--${item.tone}">${SPRITE(item.icon)}${escapeHtml(item.short)}</span>`;
        }
      });
      const done = items.filter((i) => i.final);
      const counts = (status) => items.filter((i) => i.status === status).length;
      if (summary) {
        if (done.length < items.length) {
          summary.textContent = `A ler e verificar: ${done.length} de ${items.length} concluídas…`;
        } else {
          const parts = [];
          const auto = counts("auto_approved");
          const review = counts("needs_review") + counts("duplicate");
          const failed = counts("failed");
          if (auto) parts.push(`${auto} ${auto === 1 ? "aprovada" : "aprovadas"} automaticamente`);
          if (review) parts.push(`${review} para rever`);
          if (failed) parts.push(`${failed} com erro`);
          summary.textContent = `Concluído: ${parts.join(", ") || "sem alterações"}.`;
        }
      }
      return items.length > 0 && done.length === items.length;
    });
  });

  document.querySelectorAll("[data-poll-reload]").forEach((el) => {
    poll(el.dataset.ids, (items) => {
      if (items.length && items.every((i) => i.final)) {
        window.location.reload();
        return true;
      }
      return false;
    });
  });
})();
