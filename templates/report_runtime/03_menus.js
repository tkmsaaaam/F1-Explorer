  const lapIndex = (labels, wanted) => {
    const target = decodeHtml(wanted);
    const match = labels.findIndex(label => label === target || label.endsWith(" · " + target));
    if (match >= 0) return match;
    if (target === "ラップ" || target.toLowerCase() === "lap") {
      return labels.findIndex(label => label === "ラップ" || label.endsWith(" · ラップ"));
    }
    return -1;
  };
  const menuTargets = control => {
    const menus = control.menus();
    const targets = (state.tabs.get(control.anchor) || []).slice();
    if (state.lap && !targets.some(tab => tab.menu === 0)) {
      const index = lapIndex((menus[0]?.buttons || []).map(button => button.label), state.lap);
      if (index >= 0) targets.push({menu: 0, button: index});
    }
    // Menu 0 (lap/sector) must be applied before dependent view menus.
    return targets.sort((a, b) => a.menu - b.menu);
  };
  const recordButtonClick = (control, menuIndex, buttonIndex, button) => {
    const list = (state.tabs.get(control.anchor) || []).filter(tab => tab.menu !== menuIndex);
    list.push({menu: menuIndex, button: buttonIndex});
    state.tabs.set(control.anchor, list);
    if (state.lap && menuIndex === 0) {
      const label = decodeHtml(button.label);
      if (/ラップ|^[sS][123]$| · [sS][123]$/.test(label)) state.lap = label;
    }
  };
  // Plotly applies the button before emitting the click, which rebuilds the menu
  // objects, so identity is only a fallback for the indices Plotly stores.
  const clickedIndices = (control, event) => {
    const menus = control.menus();
    const menuIndex = event?.menu?._index ?? menus.indexOf(event?.menu);
    const buttons = menus[menuIndex]?.buttons || [];
    const buttonIndex = event?.button?._index ?? buttons.indexOf(event?.button);
    return buttons[buttonIndex] ? {menuIndex, buttonIndex} : null;
  };
  // One dispatcher for both live clicks and fragment restoration.
  const applyButton = (control, menuIndex, buttonIndex, write = false) => {
    const menus = control.menus();
    const button = menus[menuIndex]?.buttons?.[buttonIndex];
    if (!button) return;
    if (write) {
      recordButtonClick(control, menuIndex, buttonIndex, button);
      writeFragment();
    }
    for (const handler of control.onButton) handler({menu: menus[menuIndex], button, menuIndex, buttonIndex});
    if (button.execute !== false) {
      window.Plotly.update(control.node, ...(button.args || []));
      window.Plotly.relayout(control.node, {[`updatemenus[${menuIndex}].active`]: buttonIndex});
    }
  };
  const restoreMenus = control => {
    for (const {menu, button} of menuTargets(control)) applyButton(control, menu, button, false);
  };
