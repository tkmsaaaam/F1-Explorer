  // R-19 pair menus carry their own identity in button.args. Python owns all
  // gap, reason, event, and axis computations in meta.pairGap.pairs; this
  // module only applies the selected payload and keeps fragment state in sync.
  function addPairGapControls(control) {
    const data = control.figure.layout.meta?.pairGap;
    const numbers = data?.driverNumbers || [];
    if (!data || numbers.length < 2) return;
    const pair = [data.initialA, data.initialB];
    control.onButton.push(event => {
      const choice = event?.button?.args?.[0];
      const menuIndex = choice?.menu;
      const chosen = numbers.indexOf(choice?.driver);
      if ((menuIndex !== 0 && menuIndex !== 1) || chosen < 0) return;
      const other = 1 - menuIndex;
      pair[menuIndex] = choice.driver;
      let swapped = false;
      if (pair[0] === pair[1]) {
        const fallback = numbers.find(number => number !== choice.driver);
        if (fallback === undefined) return;
        pair[other] = fallback;
        swapped = true;
      }
      const payload = data.pairs?.[`${pair[0]},${pair[1]}`];
      if (!payload) return;
      // Plotly takes one array per attribute with an entry per trace, and leaves
      // a trace unchanged where the entry is undefined.
      const keys = new Set(payload.traces.flatMap(trace => Object.keys(trace)));
      const traces = Object.fromEntries([...keys].map(key => [key, payload.traces.map(trace => trace[key])]));
      window.Plotly.update(control.node, traces, payload.layout);
      if (swapped) {
        const index = numbers.indexOf(pair[other]);
        recordButtonClick(control, other, index, control.menus()[other]?.buttons?.[index]);
      }
    });
  }
