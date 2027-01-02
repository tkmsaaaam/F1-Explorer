"""Shared helpers for exercising the inlined browser runtime with Node.js."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.domain.lap import Lap
from f1_explorer.visualizations.domain.tyre import Tyre
from f1_explorer.visualizations.race_pair_gap import build_pair_gap_figure
from f1_explorer.visualizations.report import SessionReport


def report_script(tmp_path: Path, session_name: str = "Race") -> str:
    """Return the embedded report runtime script without the bundled Plotly library."""

    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name=session_name), tmp_path).write().read_text()
    return re.findall(r"<script>(.*?)</script>", html, re.S)[-1]


def pair_gap_figure_json() -> str:
    """Build a compact R-19 figure for browser-runtime tests."""

    def row(number: int, lap: int, at: float, position: int, **extra):
        return {
            "DriverNumber": str(number), "Driver": {1: "VER", 2: "NOR", 3: "LEC"}[number],
            "Team": "Team", "LapNumber": lap, "Time": pd.Timedelta(seconds=at),
            "LapStartTime": pd.Timedelta(seconds=at - 90), "Position": position,
            "Compound": extra.get("compound", "SOFT"), "Stint": extra.get("stint", 1),
            "PitInTime": extra.get("pit_in", pd.NaT),
            "PitOutTime": extra.get("pit_out", pd.NaT),
        }

    rows = [
        row(1, 1, 100.0, 1),
        row(1, 2, 190.0, 2, pit_in=pd.Timedelta(seconds=185)),
        row(1, 3, 280.0, 1, pit_out=pd.Timedelta(seconds=275), compound="MEDIUM", stint=2),
        row(2, 1, 101.0, 2),
        row(2, 2, 191.0, 1),
        row(2, 3, 281.0, 2),
        row(1, 4, 370.0, 1),
        row(2, 4, 371.0, 2),
        row(3, 1, 105.0, 3),
        row(3, 2, 195.0, 3),
        row(3, 3, 285.0, 3),
    ]
    drivers = []
    for number in (1, 2, 3):
        lap_map = {}
        for item in rows:
            if int(item["DriverNumber"]) != number:
                continue
            lap_map[item["LapNumber"]] = Lap(
                90.0, item["Time"], item["Position"],
                not pd.isna(item["PitOutTime"]), Tyre(item["Compound"], True),
            )
        drivers.append(DriverLaps(Driver(number, {1: "VER", 2: "NOR", 3: "LEC"}[number], "Team"), lap_map))
    messages = pd.DataFrame({
        "Time": [pd.Timedelta(seconds=200)],
        "Message": ["5 SECOND TIME PENALTY FOR CAR 1 (VER)"],
    })
    figure = build_pair_gap_figure(drivers, pd.DataFrame(rows), messages)
    assert figure is not None
    return figure.to_json()


def run_runtime(tmp_path: Path, setup: str, body: str, fragment: str = "", session_name: str = "Race") -> None:
    """Run the runtime with a shared DOM/Plotly contract, then run the test body."""

    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    script = report_script(tmp_path, session_name)
    harness = r'''
const assert = require("node:assert/strict");
const nodes = [];
const figures = {};
let csvLink, documentClick, hashChange, intersect;
const historyCalls = [];
const updates = [];
global.location = {hash: FRAGMENT, pathname: "/report.html", search: ""};
global.history = {
  replaceState(_state, _title, url) {
    location.hash = "#" + (url.split("#")[1] || "");
    historyCalls.push(["replace", url]);
  },
  pushState(_state, _title, url) {
    location.hash = "#" + (url.split("#")[1] || "");
    historyCalls.push(["push", url]);
  },
};
const host = {children: [], append(el) {this.children.push(el);}};
global.document = {
  getElementById(key) {
    if (key === "race-driver-filter") return host;
    if (key === "anchor-target") return {scrollIntoView() {}};
    return figures[key] ? {textContent: JSON.stringify(figures[key])} : null;
  },
  querySelectorAll(selector) {return selector === "[data-plotly-source]" ? nodes : [];},
  createElement(tag) {
    let inputs = [];
    return {tag, children: [], append(...items) {this.children.push(...items);},
            setAttribute() {}, addEventListener(name, fn) {this[name] = fn;},
            set innerHTML(html) {
              inputs = [...html.matchAll(/<input ([^>]+)>/g)].map(match => {
                const input = Object.fromEntries(
                  [...match[1].matchAll(/([\w-]+)="([^"]*)"/g)].map(m => [m[1], m[2]]));
                input.addEventListener = (name, fn) => {input.handler = fn;};
                return input;
              });
            },
            querySelectorAll(selector) {return selector === "input" ? inputs : [];},
            querySelector(selector) {return selector === "output" ? {value: ""} : null;},
            click() {if (tag === "a") csvLink = this;}};
  },
  addEventListener(name, fn) {if (name === "click") documentClick = fn;},
};
global.window = {
  addEventListener(name, fn) {if (name === "hashchange") hashChange = fn;},
  Plotly: {
    newPlot(node, data, layout) {node._fullLayout = layout; node.data = data; return Promise.resolve();},
    restyle(node, update, traces) {
      if (update.visible) {
        node.data.forEach((trace, i) => {trace.visible = update.visible[i];});
        return Promise.resolve();
      }
      const trace = node.data[0];
      if (update["header.values"]) {
        [trace.header.values] = update["header.values"];
        [trace.cells.values] = update["cells.values"];
        const [fill] = update["cells.fill.color"];
        if (fill !== undefined) trace.cells.fill.color = fill;
        return Promise.resolve();
      }
      const indices = typeof traces === "number" ? [traces] :
        (Array.isArray(traces) ? traces : node.data.map((_, i) => i));
      indices.forEach(i => {
        const target = node.data[i];
        if (!target) return;
        for (const [key, value] of Object.entries(update)) {
          const raw = Array.isArray(value) ? value[0] : value;
          target[key] = Array.isArray(raw) ? raw.slice() : raw;
        }
      });
      return Promise.resolve();
    },
    update(node, ...args) {
      updates.push([node, ...args]);
      const [traceUpdate, layoutUpdate] = args;
      // Like Plotly, read each attribute's array as one entry per trace.
      for (const [key, value] of Object.entries(traceUpdate || {})) {
        node.data.forEach((trace, i) => {
          const entry = Array.isArray(value) ? value[i % value.length] : value;
          if (entry === undefined) return;
          const parts = key.split(".");
          const last = parts.pop();
          const target = parts.reduce((object, part) => (object[part] ||= {}), trace);
          target[last] = Array.isArray(entry) ? structuredClone(entry) : entry;
        });
      }
      if (layoutUpdate && node._fullLayout) {
        for (const [key, value] of Object.entries(layoutUpdate)) {
          const parts = key.split(".");
          let target = node._fullLayout;
          while (parts.length > 1) {
            const part = parts.shift();
            const indexed = part.match(/^(\w+)\[(\d+)\]$/);
            if (indexed) {
              target[indexed[1]] = target[indexed[1]] || [];
              target = target[indexed[1]][Number(indexed[2])];
            } else {
              target[part] = target[part] || {};
              target = target[part];
            }
          }
          if (target) target[parts[0]] = value;
        }
      }
      // Like Plotly, an update never emits plotly_relayout, even when it changes the layout.
      node.emit?.("plotly_update", {data: [traceUpdate], layout: layoutUpdate});
      return Promise.resolve();
    },
    relayout(node, update) {updates.push([node, update]); return Promise.resolve();},
  },
};
global.IntersectionObserver = window.IntersectionObserver = class {
  constructor(callback) {intersect = target => callback([{target, isIntersecting: true}]);}
  observe() {} unobserve() {}
};
global.setTimeout = () => 1;
const addNode = (key, figure, extra = {}) => {
  const node = {dataset: {plotlySource: key, figureKind: figure.layout.meta?.f1ExplorerKind,
                          figureAnchor: key, ...extra}, events: {},
                on(name, fn) {(this.events[name] ||= []).push(fn);},
                emit(name, event) {(this.events[name] || []).forEach(fn => fn(event));},
                parentNode: {insertBefore(el) {this.firstControl = el;}}};
  figures[key] = figure;
  nodes.push(node);
  return node;
};
// Plotly stores _index on menus and buttons, and rebuilds both (keeping each
// args[0] object) when a click's update runs, which happens before the event.
const rebuildMenus = node => {
  node._fullLayout.updatemenus = node._fullLayout.updatemenus.map((menu, _index) => ({
    ...menu, _index,
    buttons: menu.buttons.map((button, i) => ({...button, _index: i, args: button.args.slice()})),
  }));
};
const clickMenu = (node, menuIndex, buttonIndex) => {
  rebuildMenus(node);
  const menu = node._fullLayout.updatemenus[menuIndex];
  const button = menu.buttons[buttonIndex];
  menu.active = buttonIndex;
  if (button.execute !== false) window.Plotly.update(node, ...button.args);
  rebuildMenus(node);
  node.emit("plotly_buttonclicked", {menu, button, active: buttonIndex});
};
SETUP
SCRIPT
BODY
'''.replace("SCRIPT", script).replace("FRAGMENT", json.dumps(fragment)).replace("SETUP", setup).replace("BODY", body)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
