  const safeDecode = value => {
    try { return decodeURIComponent(value); } catch { return value; }
  };
  const anchorOf = node => node.dataset.figureAnchor || node.closest?.(".figure-card")?.id || node.dataset.plotlySource || "";

  // Fragment state: #<anchor>&drivers=1,44&lap=S1&sort=<anchor>:<col>:<asc|desc>&tab=<anchor>:<menu>:<button>
  const parseFragment = () => {
    const parsed = {anchor: "", drivers: null, lap: null, sorts: new Map(), tabs: new Map()};
    const hash = typeof location !== "undefined" && location.hash ? location.hash.slice(1) : "";
    if (!hash) return parsed;
    const split = hash.indexOf("&");
    const head = split < 0 ? hash : hash.slice(0, split);
    const query = head.includes("=") ? hash : (split < 0 ? "" : hash.slice(split + 1));
    if (head && !head.includes("=")) parsed.anchor = safeDecode(head);
    const params = new URLSearchParams(query);
    if (params.has("drivers")) parsed.drivers = params.get("drivers");
    if (params.has("lap")) parsed.lap = params.get("lap");
    for (const value of params.getAll("sort")) {
      const [anchor, column, direction] = value.split(":");
      if (anchor && /^\d+$/.test(column)) {
        parsed.sorts.set(anchor, {column: Number(column), dir: direction === "desc" ? "desc" : "asc"});
      }
    }
    for (const value of params.getAll("tab")) {
      const [anchor, menu, button] = value.split(":");
      if (anchor && /^\d+$/.test(menu) && /^\d+$/.test(button)) {
        const list = parsed.tabs.get(anchor) || [];
        list.push({menu: Number(menu), button: Number(button)});
        parsed.tabs.set(anchor, list);
      }
    }
    return parsed;
  };
  const writeFragment = (push = false) => {
    if (typeof history === "undefined" || typeof location === "undefined") return;
    const update = push && typeof history.pushState === "function" ? history.pushState :
      (typeof history.replaceState === "function" ? history.replaceState : null);
    if (!update) return;
    const parts = [];
    if (state.drivers !== null) parts.push(`drivers=${state.drivers}`);
    if (state.lap) parts.push(`lap=${encodeURIComponent(state.lap)}`);
    for (const [anchor, sort] of state.sorts) parts.push(`sort=${encodeURIComponent(anchor)}:${sort.column}:${sort.dir}`);
    for (const [anchor, list] of state.tabs) {
      for (const tab of list) parts.push(`tab=${encodeURIComponent(anchor)}:${tab.menu}:${tab.button}`);
    }
    const query = parts.join("&");
    const hash = state.anchor ? `#${encodeURIComponent(state.anchor)}${query ? "&" + query : ""}` : (query ? `#${query}` : "");
    try {
      if (location.hash !== hash) update.call(history, null, "", location.pathname + location.search + hash);
    } catch {
      // Some file:// origins reject history updates; the view still works without a shared URL.
    }
  };
