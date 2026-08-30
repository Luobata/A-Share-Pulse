(() => {
  const toast = document.querySelector("#app-toast");

  const showToast = (message, error = false) => {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.toggle("is-error", error);
    toast.classList.add("is-visible");
    window.setTimeout(() => toast.classList.remove("is-visible"), 2800);
  };

  const tick = () => {
    const now = new Date();
    const dateNode = document.querySelector("#live-date");
    const clockNode = document.querySelector("#live-clock");
    if (dateNode) {
      dateNode.textContent = new Intl.DateTimeFormat("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        weekday: "short",
      }).format(now);
    }
    if (clockNode) clockNode.textContent = now.toLocaleTimeString("zh-CN", { hour12: false });
  };
  tick();
  window.setInterval(tick, 1000);

  const resetDialog = (dialog) => {
    const form = dialog?.querySelector("form");
    if (!form) return;
    form.reset();
    form.querySelectorAll('input[type="checkbox"][name="enabled"], input[type="checkbox"][name="relationship_enabled"], input[type="checkbox"][name="sentiment_enabled"]').forEach((item) => {
      item.checked = true;
    });
    const hidden = form.querySelectorAll('input[type="hidden"]');
    hidden.forEach((item) => { item.value = ""; });
    const title = form.querySelector("header h2");
    if (title) title.textContent = dialog.id === "tag-dialog" ? "新建标签" : "增加关注";
    const idInput = form.elements.id;
    if (idInput) idInput.disabled = false;
  };

  document.querySelectorAll("[data-dialog-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.dialogOpen);
      resetDialog(dialog);
      dialog?.showModal();
    });
  });

  document.querySelectorAll("[data-dialog-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });

  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });

  const requestJson = async (url, options = {}) => {
    const response = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (!response.ok) {
      let message = `请求失败 (${response.status})`;
      try {
        const payload = await response.json();
        message = payload.detail || message;
      } catch (_) {
        // Keep the HTTP status fallback.
      }
      throw new Error(message);
    }
    return response.status === 204 ? null : response.json();
  };

  const submitWithLock = async (form, action) => {
    const submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      await action();
    } catch (error) {
      showToast(error.message || "保存失败", true);
      if (submit) submit.disabled = false;
    }
  };

  document.querySelectorAll("[data-watch-edit]").forEach((button) => {
    button.addEventListener("click", () => {
      const item = JSON.parse(button.dataset.item);
      const dialog = document.querySelector("#watch-dialog");
      resetDialog(dialog);
      const form = dialog.querySelector("form");
      form.elements.original_symbol.value = item.symbol;
      form.elements.symbol.value = item.symbol;
      form.elements.name.value = item.name || "";
      form.elements.note.value = item.note || "";
      form.elements.enabled.checked = Boolean(item.enabled);
      form.querySelectorAll('input[name="tags"]').forEach((input) => {
        input.checked = item.tags.includes(input.value);
      });
      form.querySelector("header h2").textContent = "编辑关注";
      dialog.showModal();
    });
  });

  const watchForm = document.querySelector("#watch-form");
  watchForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    submitWithLock(watchForm, async () => {
      const original = watchForm.elements.original_symbol.value;
      const payload = {
        symbol: watchForm.elements.symbol.value,
        name: watchForm.elements.name.value || null,
        note: watchForm.elements.note.value,
        tags: [...watchForm.querySelectorAll('input[name="tags"]:checked')].map((item) => item.value),
        enabled: watchForm.elements.enabled.checked,
      };
      const url = original ? `/api/watchlist/${encodeURIComponent(original)}` : "/api/watchlist";
      await requestJson(url, { method: original ? "PUT" : "POST", body: JSON.stringify(payload) });
      window.location.reload();
    });
  });

  document.querySelectorAll("[data-watch-delete]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm(`确认移除关注「${button.dataset.name}」？标签成员关系也会同步更新。`)) return;
      try {
        await requestJson(`/api/watchlist/${encodeURIComponent(button.dataset.watchDelete)}`, { method: "DELETE" });
        window.location.reload();
      } catch (error) {
        showToast(error.message, true);
      }
    });
  });

  const splitMembers = (value) => value
    .split(/[\s,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean);

  document.querySelectorAll("[data-tag-edit]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const result = await requestJson(`/api/tags/${encodeURIComponent(button.dataset.tagEdit)}`);
        const item = result.item;
        const dialog = document.querySelector("#tag-dialog");
        resetDialog(dialog);
        const form = dialog.querySelector("form");
        form.elements.editing_id.value = item.id;
        form.elements.id.value = item.id;
        form.elements.id.disabled = true;
        form.elements.name.value = item.name || "";
        form.elements.category.value = item.category || "feature";
        form.elements.source.value = item.source || "personal_admin";
        form.elements.description.value = item.description || "";
        form.elements.members.value = (item.members || []).join("\n");
        form.elements.enabled.checked = Boolean(item.enabled);
        form.elements.relationship_enabled.checked = Boolean(item.relationship_enabled);
        form.elements.sentiment_enabled.checked = Boolean(item.sentiment_enabled);
        form.querySelector("header h2").textContent = "编辑标签";
        dialog.showModal();
      } catch (error) {
        showToast(error.message, true);
      }
    });
  });

  const tagForm = document.querySelector("#tag-form");
  tagForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    submitWithLock(tagForm, async () => {
      const editingId = tagForm.elements.editing_id.value;
      const payload = {
        id: editingId || tagForm.elements.id.value,
        name: tagForm.elements.name.value,
        category: tagForm.elements.category.value,
        source: tagForm.elements.source.value || "personal_admin",
        description: tagForm.elements.description.value,
        members: splitMembers(tagForm.elements.members.value),
        enabled: tagForm.elements.enabled.checked,
        relationship_enabled: tagForm.elements.relationship_enabled.checked,
        sentiment_enabled: tagForm.elements.sentiment_enabled.checked,
      };
      const url = editingId ? `/api/tags/${encodeURIComponent(editingId)}` : "/api/tags";
      await requestJson(url, { method: editingId ? "PUT" : "POST", body: JSON.stringify(payload) });
      window.location.reload();
    });
  });

  document.querySelectorAll("[data-tag-delete]").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm(`确认停用或删除标签「${button.dataset.name}」？`)) return;
      try {
        await requestJson(`/api/tags/${encodeURIComponent(button.dataset.tagDelete)}`, { method: "DELETE" });
        window.location.reload();
      } catch (error) {
        showToast(error.message, true);
      }
    });
  });

  document.querySelectorAll("[data-report-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      const key = button.dataset.reportFilter;
      document.querySelectorAll("[data-report-filter]").forEach((item) => item.classList.toggle("is-active", item === button));
      document.querySelectorAll("[data-report-node]").forEach((node) => {
        node.hidden = key !== "all" && node.dataset.reportNode !== key;
      });
    });
  });

  if (window.location.hash) {
    const key = window.location.hash.slice(1);
    const filter = document.querySelector(`[data-report-filter="${CSS.escape(key)}"]`);
    if (filter && !filter.disabled) filter.click();
  }
})();
