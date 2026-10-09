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

  const memberDialog = document.querySelector("#tag-members-dialog");
  const memberState = { tagId: "", query: "", page: 1, pageCount: 1 };

  const renderMemberRows = (items) => {
    const list = memberDialog?.querySelector("[data-member-list]");
    if (!list) return;
    list.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "member-empty";
      empty.textContent = "没有匹配的个股。";
      list.append(empty);
      return;
    }
    items.forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "member-row";

      const ordinal = document.createElement("span");
      ordinal.className = "member-ordinal";
      ordinal.textContent = String((memberState.page - 1) * 80 + index + 1).padStart(3, "0");

      const identity = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = item.name;
      const symbol = document.createElement("small");
      symbol.textContent = item.symbol;
      identity.append(name, symbol);

      const flags = document.createElement("div");
      flags.className = "member-flags";
      if (item.is_holding) {
        const holding = document.createElement("span");
        holding.className = "is-holding";
        holding.textContent = "持仓";
        flags.append(holding);
      }
      if (item.is_watching) {
        const watching = document.createElement("span");
        watching.textContent = "关注";
        flags.append(watching);
      }
      if (!flags.childElementCount) {
        const ordinary = document.createElement("span");
        ordinary.className = "is-ordinary";
        ordinary.textContent = "目录成员";
        flags.append(ordinary);
      }
      const graphLink = document.createElement("a");
      graphLink.className = "member-graph-link";
      graphLink.href = `/relations/${encodeURIComponent(item.symbol)}`;
      graphLink.textContent = "图谱 ↗";
      flags.append(graphLink);
      row.append(ordinal, identity, flags);
      list.append(row);
    });
  };

  const loadTagMembers = async () => {
    if (!memberDialog || !memberState.tagId) return;
    const list = memberDialog.querySelector("[data-member-list]");
    const previous = memberDialog.querySelector("[data-member-prev]");
    const next = memberDialog.querySelector("[data-member-next]");
    list.innerHTML = '<p class="member-empty">正在读取标签成分……</p>';
    previous.disabled = true;
    next.disabled = true;
    try {
      const params = new URLSearchParams({
        q: memberState.query,
        page: String(memberState.page),
        page_size: "80",
      });
      const result = await requestJson(`/api/tags/${encodeURIComponent(memberState.tagId)}/members?${params}`);
      memberState.page = result.page;
      memberState.pageCount = result.page_count;
      memberDialog.querySelector("[data-member-title]").textContent = result.tag.name;
      memberDialog.querySelector("[data-member-meta]").textContent = `${result.tag.taxonomy || result.tag.source || "研究标签"} · 全量 ${result.tag.member_count} 只`;
      memberDialog.querySelector("[data-member-count]").textContent = `${result.count} 只`;
      memberDialog.querySelector("[data-member-page]").textContent = `${result.page} / ${result.page_count}`;
      previous.disabled = result.page <= 1;
      next.disabled = result.page >= result.page_count;
      renderMemberRows(result.items);
    } catch (error) {
      list.innerHTML = "";
      const message = document.createElement("p");
      message.className = "member-empty is-error";
      message.textContent = error.message;
      list.append(message);
    }
  };

  document.querySelectorAll("[data-tag-members]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!memberDialog) return;
      memberState.tagId = button.dataset.tagMembers;
      memberState.query = "";
      memberState.page = 1;
      memberState.pageCount = 1;
      memberDialog.querySelector("[data-member-search]").value = "";
      memberDialog.showModal();
      loadTagMembers();
    });
  });

  let memberSearchTimer;
  memberDialog?.querySelector("[data-member-search]")?.addEventListener("input", (event) => {
    window.clearTimeout(memberSearchTimer);
    memberSearchTimer = window.setTimeout(() => {
      memberState.query = event.target.value.trim();
      memberState.page = 1;
      loadTagMembers();
    }, 220);
  });
  memberDialog?.querySelector("[data-member-prev]")?.addEventListener("click", () => {
    if (memberState.page <= 1) return;
    memberState.page -= 1;
    loadTagMembers();
  });
  memberDialog?.querySelector("[data-member-next]")?.addEventListener("click", () => {
    if (memberState.page >= memberState.pageCount) return;
    memberState.page += 1;
    loadTagMembers();
  });

  const securitySearchForm = document.querySelector("[data-security-search-form]");
  const securitySearchInput = securitySearchForm?.querySelector("[data-security-search-input]");
  const securitySuggestions = securitySearchForm?.querySelector("[data-security-suggestions]");
  let securitySearchTimer;

  const renderSecuritySuggestions = (items) => {
    if (!securitySuggestions || !securitySearchInput) return;
    securitySuggestions.replaceChildren();
    if (!items.length) {
      securitySuggestions.hidden = true;
      return;
    }
    items.forEach((item) => {
      const option = document.createElement("button");
      option.type = "button";
      const name = document.createElement("strong");
      name.textContent = item.name;
      const symbol = document.createElement("small");
      symbol.textContent = item.symbol;
      option.append(name, symbol);
      option.addEventListener("click", () => {
        securitySearchInput.value = item.symbol;
        securitySuggestions.hidden = true;
        securitySearchForm.requestSubmit();
      });
      securitySuggestions.append(option);
    });
    securitySuggestions.hidden = false;
  };

  securitySearchInput?.addEventListener("input", () => {
    window.clearTimeout(securitySearchTimer);
    const query = securitySearchInput.value.trim();
    if (query.length < 2) {
      renderSecuritySuggestions([]);
      return;
    }
    securitySearchTimer = window.setTimeout(async () => {
      try {
        const result = await requestJson(`/api/securities/search?q=${encodeURIComponent(query)}&limit=10`);
        renderSecuritySuggestions(result.items);
      } catch (_) {
        renderSecuritySuggestions([]);
      }
    }, 180);
  });
  securitySearchInput?.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && securitySuggestions) securitySuggestions.hidden = true;
  });
  document.addEventListener("click", (event) => {
    if (securitySearchForm && !securitySearchForm.contains(event.target) && securitySuggestions) {
      securitySuggestions.hidden = true;
    }
  });

  const graphDataNode = document.querySelector("#relation-graph-data");
  if (graphDataNode) {
    const graph = JSON.parse(graphDataNode.textContent);
    const graphStage = document.querySelector("[data-relation-graph-stage]");
    const svg = document.querySelector("[data-relation-graph]");
    const inspector = document.querySelector("[data-relation-inspector]");
    const emptyState = document.querySelector("[data-graph-empty]");
    const thresholdInput = document.querySelector("[data-score-threshold]");
    const thresholdValue = document.querySelector("[data-score-threshold-value]");
    const filterButtons = [...document.querySelectorAll("[data-relation-filter]")];
    const ledgerRows = [...document.querySelectorAll("[data-relation-row]")];
    const SVG_NS = "http://www.w3.org/2000/svg";
    let activeFilter = "all";
    let minimumScore = 0;
    let selectedSymbol = "";
    let resizeFrame;

    const svgElement = (tag, attributes = {}) => {
      const element = document.createElementNS(SVG_NS, tag);
      Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, String(value)));
      return element;
    };

    const relationMatches = (asset, filter) => {
      const types = new Set(asset.relation_types || []);
      if (filter === "all") return true;
      if (filter === "etf") return asset.asset_type === "etf";
      if (filter === "sector") return types.has("sector_peer") || types.has("sector_etf");
      if (filter === "tag") return types.has("tag_peer");
      if (filter === "benchmark") return types.has("market_benchmark");
      if (filter === "manual") {
        return types.has("manual_etf") || (asset.sources || []).some((source) => source.endsWith("relationships.local.yaml"));
      }
      return true;
    };

    const visibleAssets = () => graph.assets.filter((asset) => asset.score >= minimumScore && relationMatches(asset, activeFilter));

    const appendText = (parent, tag, text, className) => {
      const element = document.createElement(tag);
      if (className) element.className = className;
      element.textContent = text;
      parent.append(element);
      return element;
    };

    const renderRootInspector = () => {
      if (!inspector) return;
      inspector.replaceChildren();
      const header = document.createElement("header");
      appendText(header, "span", "NODE / EVIDENCE");
      appendText(header, "em", "FOCUS");
      inspector.append(header);
      const score = document.createElement("div");
      score.className = "inspector-score is-root";
      appendText(score, "strong", "中心");
      appendText(score, "small", "当前研究标的");
      inspector.append(score);
      appendText(inspector, "h2", graph.root.name);
      appendText(inspector, "code", graph.root.symbol);
      appendText(inspector, "p", "从图中选择一个关联标的，查看关系类型、逐项加分与来源。");
      const flags = document.createElement("div");
      flags.className = "inspector-flags";
      if (graph.root.is_holding) appendText(flags, "span", "持仓");
      if (graph.root.is_watching) appendText(flags, "span", "关注");
      inspector.append(flags);
    };

    const renderAssetInspector = (asset) => {
      if (!inspector) return;
      inspector.replaceChildren();
      const header = document.createElement("header");
      appendText(header, "span", "NODE / EVIDENCE");
      appendText(header, "em", asset.asset_type === "etf" ? "ETF / INDEX" : "A-SHARE");
      inspector.append(header);

      const score = document.createElement("div");
      score.className = `inspector-score ${asset.score_band}`;
      appendText(score, "strong", String(asset.score));
      appendText(score, "small", asset.score_label);
      inspector.append(score);
      appendText(inspector, "h2", asset.name);
      appendText(inspector, "code", asset.symbol);
      appendText(inspector, "p", graph.score_definition.note);

      const relations = document.createElement("div");
      relations.className = "inspector-relations";
      (asset.relation_labels || []).forEach((label) => appendText(relations, "span", label));
      if (asset.is_holding) appendText(relations, "span", "持仓");
      if (asset.is_watching) appendText(relations, "span", "关注");
      inspector.append(relations);

      const evidenceList = document.createElement("div");
      evidenceList.className = "inspector-evidence";
      (asset.evidence || []).forEach((evidence) => {
        const row = document.createElement("div");
        appendText(row, "strong", evidence.label);
        appendText(row, "b", `+${evidence.points}`);
        appendText(row, "small", `来源：${evidence.source}`);
        evidenceList.append(row);
      });
      inspector.append(evidenceList);

      if ((asset.notes || []).length) {
        appendText(inspector, "div", asset.notes.join("；"), "inspector-notes");
      }
      const centerLink = document.createElement("a");
      centerLink.className = "inspector-center-link";
      centerLink.href = `/relations/${encodeURIComponent(asset.symbol)}`;
      centerLink.textContent = "以此标的为中心继续展开 ↗";
      inspector.append(centerLink);
    };

    const updateLedger = () => {
      ledgerRows.forEach((row) => {
        const asset = {
          score: Number(row.dataset.score || 0),
          asset_type: row.dataset.assetType,
          relation_types: (row.dataset.relations || "").split(" ").filter(Boolean),
          sources: (row.dataset.sources || "").split(" ").filter(Boolean),
        };
        row.hidden = asset.score < minimumScore || !relationMatches(asset, activeFilter);
      });
    };

    const drawGraph = () => {
      if (!svg || !graphStage) return;
      const assets = visibleAssets();
      if (selectedSymbol && !assets.some((asset) => asset.symbol === selectedSymbol)) {
        selectedSymbol = "";
        renderRootInspector();
      }
      emptyState.hidden = assets.length > 0;
      svg.replaceChildren();

      const width = Math.max(320, graphStage.clientWidth);
      const height = Math.max(480, svg.clientHeight || graphStage.clientHeight);
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      const center = { x: width / 2, y: height / 2 - 6 };
      const assetIds = new Set(assets.map((asset) => `asset:${asset.symbol}`));
      const assetEdges = graph.edges.filter((edge) => edge.type !== "taxonomy" && assetIds.has(edge.target));
      const usedHubIds = new Set(assetEdges.map((edge) => edge.source));
      const hubs = graph.hubs.filter((hub) => usedHubIds.has(hub.id));
      const hubIndex = new Map(hubs.map((hub, index) => [hub.id, index]));
      const positions = new Map([[graph.root.id, center]]);
      const minimumDimension = Math.min(width, height);
      const innerRadius = Math.max(90, minimumDimension * .21);
      const outerRadius = Math.max(160, minimumDimension * .405);
      const hubAngles = new Map();
      hubs.forEach((hub, index) => {
        const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(1, hubs.length);
        hubAngles.set(hub.id, angle);
        positions.set(hub.id, {
          x: center.x + Math.cos(angle) * innerRadius,
          y: center.y + Math.sin(angle) * innerRadius,
        });
      });

      const groupedAssets = new Map(hubs.map((hub) => [hub.id, []]));
      assets.forEach((asset) => {
        const connectedHubs = assetEdges.filter((edge) => edge.target === `asset:${asset.symbol}`).map((edge) => edge.source);
        const primary = connectedHubs.includes(asset.primary_hub_id) ? asset.primary_hub_id : connectedHubs[0];
        if (primary) groupedAssets.get(primary)?.push(asset);
      });
      hubs.forEach((hub) => {
        const groupAssets = groupedAssets.get(hub.id) || [];
        const groupAngle = hubAngles.get(hub.id);
        const sectorWidth = (Math.PI * 2) / Math.max(1, hubs.length);
        const twoRings = groupAssets.length > 8;
        const slotCount = twoRings ? Math.ceil(groupAssets.length / 2) : groupAssets.length;
        groupAssets.forEach((asset, index) => {
          const slot = twoRings ? Math.floor(index / 2) : index;
          const ringOffset = twoRings ? (index % 2 === 0 ? -20 : 24) : 0;
          const spread = Math.min(Math.PI * 1.65, sectorWidth * .78);
          const angle = groupAngle + (slot - (slotCount - 1) / 2) * (spread / Math.max(1, slotCount));
          positions.set(`asset:${asset.symbol}`, {
            x: center.x + Math.cos(angle) * (outerRadius + ringOffset),
            y: center.y + Math.sin(angle) * (outerRadius + ringOffset),
          });
        });
      });

      const edgeLayer = svgElement("g", { class: "graph-edges" });
      const nodeLayer = svgElement("g", { class: "graph-nodes" });
      svg.append(edgeLayer, nodeLayer);
      const visibleEdges = [
        ...graph.edges.filter((edge) => edge.type === "taxonomy" && usedHubIds.has(edge.target)),
        ...assetEdges,
      ];
      visibleEdges.forEach((edge) => {
        const source = positions.get(edge.source);
        const target = positions.get(edge.target);
        if (!source || !target) return;
        const line = svgElement("line", {
          x1: source.x,
          y1: source.y,
          x2: target.x,
          y2: target.y,
          class: `graph-edge ${edge.type === "taxonomy" ? "taxonomy" : "relationship"}${selectedSymbol && edge.target === `asset:${selectedSymbol}` ? " is-highlighted" : ""}`,
          "data-target": edge.target,
          "stroke-width": edge.type === "taxonomy" ? 1 : Math.max(.8, edge.score / 36),
          opacity: edge.type === "taxonomy" ? .6 : Math.max(.24, edge.score / 115),
        });
        const title = svgElement("title");
        title.textContent = edge.label;
        line.append(title);
        edgeLayer.append(line);
      });

      const rootPosition = positions.get(graph.root.id);
      const rootNode = svgElement("g", {
        class: "graph-node focus",
        transform: `translate(${rootPosition.x} ${rootPosition.y})`,
        tabindex: "0",
        role: "button",
        "aria-label": `${graph.root.name}，中心标的`,
      });
      rootNode.append(svgElement("circle", { class: "node-ring", r: 38 }));
      rootNode.append(svgElement("circle", { class: "node-halo", r: 32 }));
      rootNode.append(svgElement("circle", { class: "node-dot", r: 24 }));
      const rootLabel = svgElement("text", { class: "node-label", "text-anchor": "middle", y: 47 });
      rootLabel.textContent = graph.root.name;
      const rootMeta = svgElement("text", { class: "node-meta", "text-anchor": "middle", y: 60 });
      rootMeta.textContent = graph.root.symbol;
      rootNode.append(rootLabel, rootMeta);
      rootNode.addEventListener("click", () => {
        selectedSymbol = "";
        renderRootInspector();
        drawGraph();
      });
      nodeLayer.append(rootNode);

      hubs.forEach((hub) => {
        const position = positions.get(hub.id);
        const node = svgElement("g", {
          class: `graph-node hub ${hub.group}`,
          transform: `translate(${position.x} ${position.y})`,
          tabindex: "0",
        });
        node.append(svgElement("circle", { class: "node-halo", r: 25 }));
        node.append(svgElement("circle", { class: "node-dot", r: 17 }));
        const label = svgElement("text", { class: "node-label", "text-anchor": "middle", y: 31 });
        label.textContent = hub.label.length > 11 ? `${hub.label.slice(0, 10)}…` : hub.label;
        const meta = svgElement("text", { class: "node-meta", "text-anchor": "middle", y: 43 });
        meta.textContent = `${hub.member_count} 成员`;
        const title = svgElement("title");
        title.textContent = `${hub.label} · ${hub.subtitle}`;
        node.append(label, meta, title);
        nodeLayer.append(node);
      });

      assets.forEach((asset) => {
        const position = positions.get(`asset:${asset.symbol}`);
        if (!position) return;
        const radius = 6.5 + asset.score / 22;
        const selected = asset.symbol === selectedSymbol;
        const node = svgElement("g", {
          class: `graph-node asset ${asset.asset_type} ${asset.score_band}${selected ? " is-selected" : ""}`,
          transform: `translate(${position.x} ${position.y})`,
          tabindex: "0",
          role: "button",
          "aria-label": `${asset.name}，关联度 ${asset.score}`,
        });
        node.append(svgElement("circle", { class: "node-halo", r: radius + 7 }));
        node.append(svgElement("circle", { class: "node-dot", r: radius }));
        const label = svgElement("text", { class: "node-label", "text-anchor": "middle", y: radius + 15 });
        label.textContent = asset.name.length > 8 ? `${asset.name.slice(0, 7)}…` : asset.name;
        const meta = svgElement("text", { class: "node-meta", "text-anchor": "middle", y: radius + 27 });
        meta.textContent = `${asset.score} · ${asset.asset_type === "etf" ? "ETF" : asset.symbol.slice(2)}`;
        const title = svgElement("title");
        title.textContent = `${asset.name} · ${asset.score_label} ${asset.score} · ${(asset.relation_labels || []).join(" / ")}`;
        node.append(label, meta, title);
        const selectNode = () => {
          selectedSymbol = asset.symbol;
          renderAssetInspector(asset);
          drawGraph();
        };
        node.addEventListener("click", selectNode);
        node.addEventListener("dblclick", () => { window.location.href = `/relations/${encodeURIComponent(asset.symbol)}`; });
        node.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            selectNode();
          }
        });
        nodeLayer.append(node);
      });
    };

    const refreshGraph = () => {
      if (thresholdValue) thresholdValue.textContent = String(minimumScore);
      updateLedger();
      drawGraph();
    };
    filterButtons.forEach((button) => {
      button.addEventListener("click", () => {
        activeFilter = button.dataset.relationFilter;
        filterButtons.forEach((item) => item.classList.toggle("is-active", item === button));
        refreshGraph();
      });
    });
    thresholdInput?.addEventListener("input", () => {
      minimumScore = Number(thresholdInput.value);
      refreshGraph();
    });
    if (graphStage && "ResizeObserver" in window) {
      const observer = new ResizeObserver(() => {
        window.cancelAnimationFrame(resizeFrame);
        resizeFrame = window.requestAnimationFrame(drawGraph);
      });
      observer.observe(graphStage);
    }
    renderRootInspector();
    refreshGraph();
  }

  const chartPalette = ["#f6b94c", "#74c9c2", "#e88c67", "#a8c66c", "#c9a3df", "#d9c99f", "#7fa7d8", "#e5a7ad"];
  const chartSvgElement = (tag, attributes = {}) => {
    const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, String(value)));
    return element;
  };
  const appendChartText = (parent, tag, value, className) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    element.textContent = value;
    parent.append(element);
    return element;
  };

  document.querySelectorAll("[data-sentiment-history-slot]").forEach((slot) => {
    const reportNode = slot.closest("[data-report-node]");
    const dataNode = reportNode?.querySelector("[data-sentiment-history-data]");
    if (!dataNode) return;
    let history;
    try {
      history = JSON.parse(dataNode.textContent);
    } catch (_) {
      return;
    }
    const dates = history.dates || [];
    const groups = (history.groups || []).filter((group) => (group.series || []).length);
    if (!dates.length || !groups.length) return;
    const [scoreMin, scoreMax] = history.score_range || [0, 100];
    const neutralScore = history.score_neutral ?? 50;
    const scaleLabel = history.score_model ? "连续分" : "旧版广度";
    const validScore = (score) => Number.isFinite(score) && score >= scoreMin && score <= scoreMax;

    const deck = document.createElement("div");
    deck.className = "sentiment-chart-deck";
    groups.forEach((group, groupIndex) => {
      const panel = document.createElement("section");
      panel.className = "sentiment-chart-panel";
      const header = document.createElement("header");
      const heading = document.createElement("div");
      appendChartText(heading, "span", `SENTIMENT CURVE / ${String(groupIndex + 1).padStart(2, "0")}`);
      appendChartText(heading, "h4", group.title || "情绪分曲线");
      header.append(heading);
      appendChartText(header, "small", `${dates.length} 个交易日 · ${scoreMin}—${scoreMax} · ${scaleLabel}`);
      panel.append(header);

      const legend = document.createElement("div");
      legend.className = "sentiment-chart-legend";
      const svg = chartSvgElement("svg", {
        viewBox: "0 0 960 310",
        role: "img",
        "aria-label": `${group.title || "情绪"}过去${dates.length}个交易日${scoreMin}到${scoreMax}分曲线（${scaleLabel}）`,
      });
      const title = chartSvgElement("title");
      title.textContent = `${group.title || "情绪"}过去${dates.length}个交易日情绪分`;
      svg.append(title);
      const left = 48;
      const right = 22;
      const top = 18;
      const bottom = 38;
      const plotWidth = 960 - left - right;
      const plotHeight = 310 - top - bottom;
      const xFor = (index) => left + (dates.length === 1 ? plotWidth / 2 : (index / (dates.length - 1)) * plotWidth);
      const yFor = (score) => top + ((scoreMax - Number(score)) / (scoreMax - scoreMin)) * plotHeight;

      [scoreMax, 75, neutralScore, 25, scoreMin].forEach((value) => {
        const y = yFor(value);
        svg.append(chartSvgElement("line", {
          x1: left,
          x2: left + plotWidth,
          y1: y,
          y2: y,
          class: value === neutralScore ? "sentiment-grid is-neutral" : "sentiment-grid",
        }));
        const label = chartSvgElement("text", { x: left - 10, y: y + 4, class: "sentiment-axis-label", "text-anchor": "end" });
        label.textContent = String(value);
        svg.append(label);
      });
      const labelIndexes = [...new Set([0, Math.floor((dates.length - 1) / 2), dates.length - 1])];
      labelIndexes.forEach((index) => {
        const label = chartSvgElement("text", {
          x: xFor(index),
          y: 298,
          class: "sentiment-axis-label is-date",
          "text-anchor": index === 0 ? "start" : (index === dates.length - 1 ? "end" : "middle"),
        });
        label.textContent = String(dates[index]).slice(5);
        svg.append(label);
      });

      (group.series || []).forEach((series, seriesIndex) => {
        const color = chartPalette[seriesIndex % chartPalette.length];
        const points = new Map((series.points || []).map((point) => [point.date, point]));
        const lineGroup = chartSvgElement("g", { class: "sentiment-series" });
        let pathData = "";
        let drawing = false;
        let latestPoint = null;
        dates.forEach((sessionDate, index) => {
          const point = points.get(sessionDate);
          if (!point || !validScore(point.score)) {
            drawing = false;
            return;
          }
          const x = xFor(index);
          const y = yFor(point.score);
          pathData += `${drawing ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)} `;
          drawing = true;
          latestPoint = { ...point, x, y };
          const hit = chartSvgElement("circle", { cx: x, cy: y, r: 7, class: "sentiment-point-hit" });
          const pointTitle = chartSvgElement("title");
          const sample = point.configured_member_count
            ? ` · 可评分${point.scored_member_count ?? point.available_member_count}/${point.configured_member_count}`
            : "";
          pointTitle.textContent = `${series.name} · ${sessionDate} · ${Number(point.score).toFixed(1)}分${sample}`;
          hit.append(pointTitle);
          lineGroup.append(hit);
        });
        if (pathData) {
          lineGroup.prepend(chartSvgElement("path", {
            d: pathData.trim(),
            class: "sentiment-line",
            stroke: color,
          }));
        }
        if (latestPoint) {
          lineGroup.append(chartSvgElement("circle", {
            cx: latestPoint.x,
            cy: latestPoint.y,
            r: 3.5,
            fill: color,
            class: "sentiment-latest-point",
          }));
        }
        svg.append(lineGroup);

        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "sentiment-legend-item";
        toggle.setAttribute("aria-pressed", "true");
        const swatch = document.createElement("i");
        swatch.style.background = color;
        toggle.append(swatch);
        appendChartText(toggle, "span", series.name || series.id);
        const currentScore = points.get(dates[dates.length - 1])?.score;
        appendChartText(
          toggle,
          "strong",
          validScore(currentScore) ? Number(currentScore).toFixed(1) : "—",
        );
        toggle.addEventListener("click", () => {
          const visible = toggle.getAttribute("aria-pressed") === "true";
          toggle.setAttribute("aria-pressed", String(!visible));
          toggle.classList.toggle("is-muted", visible);
          lineGroup.classList.toggle("is-muted", visible);
        });
        legend.append(toggle);
      });
      panel.append(legend, svg);
      deck.append(panel);
    });
    slot.replaceChildren(deck);
  });

  const reportFilters = [...document.querySelectorAll("[data-report-filter]")];
  const reportNodes = [...document.querySelectorAll("[data-report-node]")];
  const reportTimeline = document.querySelector(".report-timeline");
  const activateReportFilter = (button, { updateHash = true, behavior = "smooth" } = {}) => {
    const key = button.dataset.reportFilter;
    reportFilters.forEach((item) => {
      const active = item === button;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-pressed", String(active));
    });
    reportNodes.forEach((node) => {
      node.hidden = key !== "all" && node.dataset.reportNode !== key;
    });
    const target = key === "all"
      ? reportTimeline
      : reportNodes.find((node) => node.dataset.reportNode === key);
    window.requestAnimationFrame(() => target?.scrollIntoView({ block: "start", behavior }));
    if (updateHash) {
      const url = new URL(window.location.href);
      url.hash = key === "all" ? "" : key;
      window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
  };
  reportFilters.forEach((button) => {
    button.addEventListener("click", () => {
      const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      activateReportFilter(button, { behavior: reducedMotion ? "auto" : "smooth" });
    });
  });

  if (window.location.hash) {
    const key = window.location.hash.slice(1);
    const filter = document.querySelector(`[data-report-filter="${CSS.escape(key)}"]`);
    if (filter && !filter.disabled) activateReportFilter(filter, { updateHash: false, behavior: "auto" });
  }
})();
