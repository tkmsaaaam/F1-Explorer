  const decodeHtml = value => String(value ?? "").replace(/<br\s*\/?>/gi, " ")
    .replace(/<[^>]+>/g, "").replace(/&nbsp;/gi, " ").replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<").replace(/&gt;/gi, ">").replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#(\d+);/g, (_, code) => String.fromCodePoint(Number(code)))
    .replace(/&#x([0-9a-f]+);/gi, (_, code) => String.fromCodePoint(parseInt(code, 16)))
    .trim();
  // Annotations after <br> (e.g. "85.300<br>(S1)") must not force lexicographic order.
  const sortText = value => decodeHtml(String(value ?? "").split(/<br\s*\/?>/i)[0]);
  const parseCell = value => {
    const plain = sortText(value);
    if (!plain || /^[-—–]+$/.test(plain) || /^(n\/a|unknown|欠測|削除)$/i.test(plain)) return null;
    const clock = /^(\d+):(\d{1,2}(?:\.\d+)?)$/.exec(plain);
    if (clock) return {type: "number", value: Number(clock[1]) * 60 + Number(clock[2])};
    const numeric = Number(plain.replace(/,/g, ""));
    if (Number.isFinite(numeric)) return {type: "number", value: numeric};
    return {type: "text", value: plain.toLowerCase()};
  };
  const sortRows = (columns, column, dir) => {
    const keys = (columns[column] || []).map(parseCell);
    const numeric = keys.every(key => key === null || key.type === "number");
    const factor = dir === "desc" ? -1 : 1;
    return keys.map((_, index) => index).sort((a, b) => {
      if (keys[a] === null && keys[b] === null) return a - b;
      if (keys[a] === null) return 1;
      if (keys[b] === null) return -1;
      let result = numeric ? keys[a].value - keys[b].value :
        keys[a].value < keys[b].value ? -1 : keys[a].value > keys[b].value ? 1 : 0;
      return result ? result * factor : a - b;
    });
  };
  const csvCell = value => {
    const text = decodeHtml(value).replace(/\r?\n/g, " ");
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const downloadCsv = (filename, text) => {
    const url = URL.createObjectURL(new Blob(["\ufeff" + text], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    if (typeof setTimeout === "function") setTimeout(() => URL.revokeObjectURL(url), 60000);
  };
  const disambiguate = (names, labels) => names.map((name, i) =>
    names.indexOf(name) !== names.lastIndexOf(name) ? (labels[i] ?? name) : name);
  const projectTable = (entry, columns, rows) => ({
    header: columns.map(column => entry.header[column]),
    values: columns.map(column => rows.map(row => (entry.values[column] || [])[row] ?? "")),
    colors: columns.map(column => rows.map(row => (entry.colors[column] || [])[row] ?? "")),
  });

  // Plain tables get column sorting and CSV export of the currently visible rows/columns.
  // Variant buttons supply alternate cell columns; their payloads are refreshed
  // when sorting changes so Plotly's own menu updates stay in sync with sorting/CSV.
  const addTableControls = (control, variantButtons = []) => {
    const {node, figure, anchor, raceBase} = control;
    const meta = figure.layout?.meta || {};
    const isRaceTable = meta.f1ExplorerKind === "raceLapTimeTable";
    const driverNumbers = meta.driverNumbers || [];
    const traces = raceBase || (figure.data || []).filter(trace => trace.type === "table");
    if (!traces.length) return null;
    const base = traces.map(trace => ({
      header: (trace.header?.values || []).slice(),
      values: (trace.cells?.values || []).map(column => column.slice()),
      colors: (trace.cells?.fill?.color || []).map(column => column.slice()),
    }));
    if (raceBase && base.length) {
      // Race tables disambiguate duplicate headers on initial plot, but sorting
      // and filtering must keep the original driver header labels.
      const labels = driverNumbers.map(number => drivers.get(number)?.label ?? "");
      disambiguate(base[0].header.slice(1), labels).forEach((header, i) => { base[0].header[i + 1] = header; });
    }
    const displayedColumns = index => isRaceTable ?
      [0, ...driverNumbers.map((number, i) => selected.has(number) ? i + 1 : -1).filter(i => i >= 0)] :
      base[index].header.map((_, i) => i);
    // Plotly reads the outer array as one entry per trace; the table is trace 0.
    const variantColumns = variantButtons.map(button =>
      button?.args?.[0]?.["cells.values"]?.[0]?.map(column => column.slice()) || null);
    const displayedRows = (index, columns = base[index].values) =>
      sortState.column >= 0 && sortState.column < base[index].header.length ?
        sortRows(columns, sortState.column, sortState.dir) :
        (columns[0] || []).map((_, row) => row);
    const refreshVariants = () => {
      variantButtons.forEach((button, index) => {
        if (!variantColumns[index]) return;
        const source = variantColumns[index];
        const view = projectTable({...base[0], values: source}, displayedColumns(0), displayedRows(0, source));
        button.args[0]["cells.values"] = [view.values];
      });
    };
    const apply = () => {
      const merged = {"header.values": [], "cells.values": [], "cells.fill.color": []};
      for (let index = 0; index < base.length; index++) {
        const view = projectTable(base[index], displayedColumns(index), displayedRows(index));
        merged["header.values"].push(view.header);
        merged["cells.values"].push(view.values);
        // Undefined leaves the default fill; empty colors would paint cells black.
        merged["cells.fill.color"].push(base[index].colors.length ? view.colors : undefined);
      }
      window.Plotly.restyle(node, merged, base.map((_, index) => index));
    };
    const setSort = (column, dir, write = true, applyNow = true) => {
      sortState.column = column;
      sortState.dir = dir;
      select.value = String(column);
      direction.disabled = column < 0;
      direction.textContent = dir === "desc" ? "降順" : "昇順";
      if (column < 0) state.sorts.delete(anchor);
      else state.sorts.set(anchor, {column, dir});
      if (write) writeFragment();
      if (applyNow) {
        refreshVariants();
        apply();
      }
    };
    const syncFromState = () => {
      const saved = state.sorts.get(anchor);
      const column = saved && saved.column < base[0].header.length ? saved.column : -1;
      const dir = saved ? saved.dir : "asc";
      setSort(column, dir, false, column !== sortState.column || dir !== sortState.dir);
    };
    const sortState = {column: -1, dir: "asc"};

    const controls = document.createElement("div");
    controls.className = "table-controls";
    const label = document.createElement("label");
    label.textContent = "並び替え ";
    const select = document.createElement("select");
    select.setAttribute?.("aria-label", "並び替え列");
    const none = document.createElement("option");
    none.value = "-1";
    none.textContent = "並び替えなし";
    select.append(none);
    base[0].header.forEach((header, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = `列${index + 1}: ${decodeHtml(header) || "—"}`;
      select.append(option);
    });
    select.value = "-1";
    label.append(select);
    const direction = document.createElement("button");
    direction.type = "button";
    direction.disabled = true;
    direction.textContent = "昇順";
    direction.addEventListener("click", () => {
      if (sortState.column >= 0) setSort(sortState.column, sortState.dir === "desc" ? "asc" : "desc");
    });
    select.addEventListener("change", () => setSort(Number(select.value), sortState.dir));
    const exportButton = document.createElement("button");
    exportButton.type = "button";
    exportButton.textContent = "CSV出力";
    exportButton.addEventListener("click", () => {
      const lines = [];
      base.forEach((entry, index) => {
        const columns = displayedColumns(index);
        const rows = displayedRows(index);
        const view = projectTable(entry, columns, rows);
        if (base.length > 1) lines.push(csvCell(entry.header[0] || `表${index + 1}`));
        lines.push(view.header.map(csvCell).join(","));
        for (let row = 0; row < rows.length; row++) {
          lines.push(view.values.map(column => csvCell(column[row])).join(","));
        }
        lines.push("");
      });
      downloadCsv(`${anchor || node.dataset.plotlySource || "table"}.csv`, lines.join("\r\n"));
    });
    // Button payloads may already be sorted, so the base comes from the original
    // columns. Plotly clones buttons but keeps the args[0] object.
    const setVariant = button => {
      const source = variantColumns[variantButtons.findIndex(item => item.args[0] === button?.args?.[0])];
      if (source) base[0].values = source.map(column => column.slice());
    };
    controls.append(label, direction, exportButton);
    node.parentNode?.insertBefore(controls, node);
    return {apply, syncFromState, setVariant};
  };
