  const nodes = document.querySelectorAll("[data-plotly-source]");
  const readFigure = node => {
    const source = document.getElementById(node.dataset.plotlySource);
    return source && JSON.parse(source.textContent);
  };
  let state = parseFragment();

  // Read only the two linked figures before lazy rendering. Their driver orders can differ.
  const raceFigures = new Map(); // node -> {figure, base}
  const drivers = new Map();
  for (const node of nodes) {
    if (!["raceLapTime", "raceLapTimeTable"].includes(node.dataset.figureKind)) continue;
    const figure = readFigure(node);
    const meta = figure?.layout?.meta;
    if (!meta?.driverNumbers?.length) continue;
    const base = node.dataset.figureKind === "raceLapTimeTable" ?
      (figure.data || []).filter(trace => trace.type === "table")
        .map(trace => JSON.parse(JSON.stringify(trace))) : null;
    raceFigures.set(node, {figure, base});
    meta.driverNumbers.forEach((number, i) => {
      const name = meta.driverNames?.[i] ?? figure.data[0].header?.values[i + 1] ?? `#${number}`;
      const team = meta.driverTeams?.[i] || drivers.get(number)?.team;
      const label = name === `#${number}` ? name : `#${number} ${name}`;
      drivers.set(number, {label, team});
    });
  }

  const parseDrivers = value => value === "none" ? new Set() :
    value ? new Set(value.split(",").filter(number => drivers.has(number))) : new Set(drivers.keys());
  const selected = parseDrivers(state.drivers);
  if (drivers.size) {
    state.drivers = selected.size === drivers.size ? null :
      selected.size === 0 ? "none" : [...selected].join(",");
  }
  const controlsByNode = new Map();
  let syncDriverUi = null;
  const applySelection = (numbers, write = true) => {
    selected.clear();
    for (const number of numbers) selected.add(number);
    if (syncDriverUi) syncDriverUi();
    if (write && raceFigures.size) {
      state.drivers = selected.size === 0 ? "none" :
        selected.size === drivers.size ? null : [...selected].join(",");
      writeFragment();
    }
    for (const control of controlsByNode.values()) {
      if (control.applyDriver) control.applyDriver();
    }
  };
  const addDriverFilter = () => {
    const controls = document.createElement("fieldset");
    controls.className = "driver-filter";
    const legend = document.createElement("legend");
    const targets = Array.from(raceFigures.keys(), node => node.dataset.figureKind === "raceLapTime" ? "R-02" : "R-08");
    legend.textContent = `ラップタイムの車両選択（${targets.join("・")}）`;
    controls.append(legend);
    const hint = document.createElement("p");
    hint.textContent = "ラップタイムを表示するドライバーを選択してください。";
    const inputs = new Map();
    const teams = new Map();
    syncDriverUi = () => {
      for (const number of drivers.keys()) {
        const checked = selected.has(number);
        inputs.get(number).checked = checked;
      }
      for (const {input, members} of teams.values()) {
        const count = members.filter(number => selected.has(number)).length;
        input.checked = count === members.length;
        input.indeterminate = count > 0 && count < members.length;
      }
      hint.hidden = selected.size > 0;
    };
    const change = (numbers, checked) => {
      const target = new Set(selected);
      for (const number of numbers) {
        if (checked) target.add(number);
        else target.delete(number);
      }
      applySelection(target);
    };
    for (const [text, checked] of [["全選択", true], ["全解除", false]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = text;
      button.addEventListener("click", () => change(drivers.keys(), checked));
      controls.append(button);
    }
    const checkbox = (group, value, text, members) => {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = value;
      input.checked = true;
      input.addEventListener("change", () => change(members, input.checked));
      label.append(input, " " + text);
      group.append(label);
      return input;
    };
    const teamGroup = document.createElement("div");
    const driverGroup = document.createElement("div");
    for (const [number, {label, team}] of drivers) {
      const input = checkbox(driverGroup, number, label, [number]);
      input.checked = selected.has(number);
      inputs.set(number, input);
      if (!team) continue;
      if (!teams.has(team)) {
        const members = [];
        teams.set(team, {members, input: checkbox(teamGroup, team, team, members)});
      }
      teams.get(team).members.push(number);
    }
    if (teams.size) controls.append(teamGroup);
    hint.hidden = selected.size > 0;
    controls.append(driverGroup, hint);
    document.getElementById("race-driver-filter").append(controls);
  };
  if (drivers.size) addDriverFilter();

  const render = node => {
    if (node.dataset.rendered) return;
    const raceEntry = raceFigures.get(node);
    const figure = raceEntry ? raceEntry.figure : readFigure(node);
    if (!figure || !window.Plotly) return;
    figure.layout = Object.assign({}, figure.layout || {});
    const table = Array.isArray(figure.data) && figure.data.some((trace) => trace.type === "table");
    const figureKind = figure.layout.meta && figure.layout.meta.f1ExplorerKind;
    const telemetry = figureKind === "telemetryComparison";
    const trackMap = ["trackMap", "qualifyingTrackMap", "trackMapComparison"].includes(figureKind);
    const lineChart = !table && !telemetry && !trackMap && Array.isArray(figure.data) &&
      figure.data.some((trace) => (trace.type === "scatter" || trace.type === "scattergl") &&
        typeof trace.mode === "string" && trace.mode.includes("lines"));
    const bestComparison = ["practiceBest", "qualifyingBest"].includes(figureKind);
    const minimumHeight = table ? 900 : 640;
    figure.layout.height = Math.max(Number(figure.layout.height) || 0, minimumHeight);
    figure.layout.autosize = true;
    const titleText = figure.layout.title && typeof figure.layout.title.text === "string" ? figure.layout.title.text : "";
    const configuredYAxisRange = figure.layout.yaxis && Array.isArray(figure.layout.yaxis.range) ? figure.layout.yaxis.range : [];
    const descendingYAxisRange = configuredYAxisRange.length === 2 &&
      Number(configuredYAxisRange[0]) > Number(configuredYAxisRange[1]);
    const reverseYAxis = !table && !trackMap && figure.layout.yaxis && typeof figure.layout.yaxis === "object" &&
      (figure.layout.yaxis.autorange === "reversed" || descendingYAxisRange || /lap time/i.test(titleText));
    const explicitYAxisRange = reverseYAxis && Array.isArray(figure.layout.yaxis.range) && figure.layout.yaxis.range.length === 2;
    if (reverseYAxis) {
      figure.layout.yaxis = Object.assign({}, figure.layout.yaxis, explicitYAxisRange ? {autorange: false} : {autorange: "reversed"});
    }
    const allYValues = (figure.data || []).flatMap((trace) => Array.isArray(trace.y) ? trace.y : [])
      .filter((value) => typeof value === "number" && Number.isFinite(value));
    if (lineChart) {
      figure.layout.xaxis = Object.assign({}, figure.layout.xaxis || {}, {
        rangeslider: Object.assign({}, (figure.layout.xaxis || {}).rangeslider || {}, {visible: true}),
      });
      if (configuredYAxisRange.length !== 2 && allYValues.length >= 2) {
        const low = Math.min(...allYValues), high = Math.max(...allYValues);
        const padding = (high - low || Math.max(Math.abs(high), 1)) * 0.02;
        figure.layout.yaxis = Object.assign({}, figure.layout.yaxis || {}, {
          autorange: false,
          range: reverseYAxis ? [high + padding, low - padding] : [low - padding, high + padding],
        });
      }
    }
    if (raceEntry) {
      const labels = figure.layout.meta.driverNumbers.map(number => drivers.get(number)?.label ?? "");
      if (table) {
        const header = figure.data[0].header.values;
        figure.data[0].header.values = [header[0], ...disambiguate(header.slice(1), labels)];
      } else {
        const names = figure.data.map(trace => trace.name);
        disambiguate(names, labels).forEach((name, i) => { figure.data[i].name = name; });
      }
    }
    const control = {
      node, figure, anchor: anchorOf(node), raceBase: raceEntry?.base || null,
      menus: () => node._fullLayout?.updatemenus || figure.layout?.updatemenus || [],
      onButton: [], table: null, applyDriver: null,
      applyButton: (menu, button, write) => applyButton(control, menu, button, write),
      restoreMenus: () => restoreMenus(control),
    };
    controlsByNode.set(node, control);
    if (table && !bestComparison) {
      const variantButtons = ["racePace", "tirePaceTrend", "undercut"].includes(figureKind) ?
        (figure.layout.updatemenus?.[0]?.buttons || [])
          .filter(button => Array.isArray(button?.args?.[0]?.["cells.values"])) : [];
      control.table = addTableControls(control, variantButtons);
      if (node.dataset.figureKind === "raceLapTimeTable") control.applyDriver = control.table?.apply || null;
      if (variantButtons.length) {
        // Variant buttons already carry sorted cells; only keep the table base in sync.
        control.onButton.push(({button}) => control.table.setVariant(button?.args?.[0]?.["cells.values"]));
      }
    } else if (node.dataset.figureKind === "raceLapTime") {
      const driverNumbers = figure.layout.meta.driverNumbers;
      control.applyDriver = () => window.Plotly.restyle(node, {
        visible: driverNumbers.map(number => selected.has(number)),
      });
    }
    window.Plotly.newPlot(node, figure.data || [], figure.layout || {}, {responsive: true, displaylogo: false, scrollZoom: trackMap}).then(() => {
      // Plotly attaches its event methods during newPlot.
      node.on("plotly_buttonclicked", event => {
        // Figure-specific handlers run for every click, including custom buttons
        // that Plotly does not execute (execute: false).
        for (const handler of control.onButton) handler(event);
        const menus = control.menus();
        const menuIndex = menus.findIndex(menu => menu === event?.menu);
        const buttonIndex = menuIndex < 0 ? -1 : (menus[menuIndex].buttons || []).indexOf(event?.button);
        if (buttonIndex >= 0) {
          recordButtonClick(control, menuIndex, buttonIndex, menus[menuIndex].buttons[buttonIndex]);
          writeFragment();
        }
      });
      if (control.table) control.table.syncFromState();
      if (control.applyDriver) control.applyDriver();
      if (figureKind === "trackMapComparison") {
        const meta = figure.layout.meta;
        let selectedDriver = meta.selectedDriver;
        let selectedMetric = meta.selectedMetric;
        control.onButton.push(({button}) => {
          const choice = button?.args?.[0];
          if (!choice || (!choice.metric && !choice.driverNumber)) return;
          if (choice.metric) selectedMetric = choice.metric;
          if (choice.driverNumber) selectedDriver = choice.driverNumber;
          const candidates = meta.drivers.filter((driver) => figure.data.some((trace) =>
            trace.meta.driverNumber === driver.number && trace.meta.metric === selectedMetric));
          if (!candidates.some((driver) => driver.number === selectedDriver)) {
            selectedDriver = candidates.length ? candidates[0].number : null;
          }
          const visible = figure.data.map((trace) =>
            trace.meta.driverNumber === selectedDriver && trace.meta.metric === selectedMetric);
          const label = selectedMetric === "Speed" ? "速度" : "ギア";
          const driver = candidates.find((driver) => driver.number === selectedDriver);
          const buttons = candidates.map((driver) => ({
            label: driver.label, method: "update", execute: false, args: [{driverNumber: driver.number}],
          }));
          window.Plotly.update(node, {visible}, {
            "title.text": `${label} — ${driver ? driver.label : "有効なデータなし"}`,
            "updatemenus[0].active": selectedMetric === "Speed" ? 0 : 1,
            "updatemenus[1].buttons": buttons,
            "updatemenus[1].active": candidates.findIndex((driver) => driver.number === selectedDriver),
          });
        });
      }
      if (bestComparison) {
        control.onButton.push(({button, menuIndex, buttonIndex}) => {
          if (button.label !== "タイム" && button.label !== "最速比率") return;
          const [traces, layout] = button.args;
          const values = (node.data[traces.visible.indexOf(true)]?.y || []).filter(Number.isFinite);
          const axis = {...layout, "yaxis.autorange": !values.length, [`updatemenus[${menuIndex}].active`]: buttonIndex};
          if (values.length) {
            const low = Math.min(...values);
            const high = Math.max(...values);
            const padding = Math.max((high - low) * 0.08, high * 0.01);
            axis["yaxis.range"] = [Math.max(0, low - padding), high + padding];
          }
          window.Plotly.update(node, traces, axis);
        });
      }
      if (figureKind === "pairGap") addPairGapControls(control);
      control.restoreMenus();
      if (lineChart && allYValues.length >= 2) {
        const domainLow = Math.min(...allYValues);
        const domainHigh = Math.max(...allYValues);
        const span = domainHigh - domainLow || Math.max(Math.abs(domainHigh), 1);
        const padding = span * 0.02;
        const initialRange = configuredYAxisRange.length === 2 ? configuredYAxisRange :
          (node._fullLayout.yaxis.range || [domainLow - padding, domainHigh + padding]);
        const initialLow = Math.min(...initialRange);
        const initialHigh = Math.max(...initialRange);
        // Include explicit bounds (e.g. 60s even when all gaps are smaller).
        const minimum = Math.min(domainLow - padding, initialLow);
        const maximum = Math.max(domainHigh + padding, initialHigh);
        const controls = document.createElement("div");
        controls.className = "y-range-controls";
        controls.innerHTML = `<label>Y range</label><div class="dual-range"><input aria-label="Y minimum" type="range" min="${minimum}" max="${maximum}" step="any" value="${initialLow}"><input aria-label="Y maximum" type="range" min="${minimum}" max="${maximum}" step="any" value="${initialHigh}"></div><output class="y-range-values">${initialLow.toFixed(3)} – ${initialHigh.toFixed(3)}</output>`;
        node.parentNode?.insertBefore(controls, node);
        const sliders = controls.querySelectorAll("input");
        const output = controls.querySelector("output");
        const applyYRange = () => {
          let low = Number(sliders[0].value);
          let high = Number(sliders[1].value);
          if (low > high) [low, high] = [high, low];
          output.value = `${low.toFixed(3)} – ${high.toFixed(3)}`;
          const range = reverseYAxis ? [high, low] : [low, high];
          window.Plotly.relayout(node, {"yaxis.autorange": false, "yaxis.range": range});
        };
        sliders.forEach((slider) => slider.addEventListener("input", applyYRange));
        node.on("plotly_relayout", () => {
          const range = node._fullLayout.yaxis.range;
          const low = Math.min(...range), high = Math.max(...range);
          // Recompute bounds from current data so switching pairs also shrinks
          // the sliders, while keeping manual range changes inside their bounds.
          const values = (node.data || []).flatMap(trace => Array.isArray(trace.y) ? trace.y : [])
            .filter(value => typeof value === "number" && Number.isFinite(value));
          const dataLow = values.length ? Math.min(...values) : low;
          const dataHigh = values.length ? Math.max(...values) : high;
          const padding = values.length ? (dataHigh - dataLow || Math.max(Math.abs(dataHigh), 1)) * 0.02 : 0;
          sliders.forEach((slider) => {
            slider.min = Math.min(low, dataLow - padding);
            slider.max = Math.max(high, dataHigh + padding);
          });
          sliders[0].value = low;
          sliders[1].value = high;
          output.value = `${low.toFixed(3)} – ${high.toFixed(3)}`;
        });
      }
      node.on("plotly_relayout", (event) => {
        if (!reverseYAxis || !event || event["yaxis.autorange"] !== true || allYValues.length < 2) return;
        window.Plotly.relayout(node, {
          "yaxis.autorange": false,
          "yaxis.range": [Math.max(...allYValues), Math.min(...allYValues)],
        });
      });
    });
    node.dataset.rendered = "1";
  };
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver((entries) => entries.forEach((entry) => { if (entry.isIntersecting) { render(entry.target); observer.unobserve(entry.target); } }), {rootMargin: "300px"});
    nodes.forEach((node) => observer.observe(node));
  } else { nodes.forEach(render); }
  document.querySelectorAll(".zoomable-image").forEach((image) => {
    image.addEventListener("click", () => {
      const bytes = Uint8Array.from(atob(image.src.split(",")[1]), (char) => char.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], {type: "image/png"}));
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    });
  });
  const scrollToAnchor = id => {
    const target = document.getElementById(id);
    if (target && typeof target.scrollIntoView === "function") target.scrollIntoView();
  };
  if (state.anchor) Promise.resolve().then(() => scrollToAnchor(state.anchor));
  if (typeof document.addEventListener === "function") {
    document.addEventListener("click", event => {
      const link = event.target?.closest?.("a[href^='#']");
      if (!link) return;
      const href = link.getAttribute("href") || "";
      if (href.includes("&") || href.length < 2) return;
      const id = safeDecode(href.slice(1));
      if (!document.getElementById(id)) return;
      event.preventDefault();
      state.anchor = id;
      writeFragment(true);
      scrollToAnchor(id);
    });
  }
  if (typeof window.addEventListener === "function") {
    window.addEventListener("hashchange", () => {
      state = parseFragment();
      if (drivers.size) applySelection(parseDrivers(state.drivers), false);
      for (const control of controlsByNode.values()) {
        if (control.table) control.table.syncFromState();
        control.restoreMenus();
      }
      if (state.anchor) scrollToAnchor(state.anchor);
    });
  }
