"""Shared helpers for exercising the inlined browser runtime with Node.js."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from f1_explorer.visualizations.report import SessionReport


def report_script(tmp_path: Path, session_name: str = "Race") -> str:
    """Return the embedded report runtime script without the bundled Plotly library."""

    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name=session_name), tmp_path).write().read_text()
    return re.findall(r"<script>(.*?)</script>", html, re.S)[-1]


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
    return {tag, children: [], append(...items) {this.children.push(...items);},
            setAttribute() {}, addEventListener(name, fn) {this[name] = fn;},
            click() {if (tag === "a") csvLink = this;}};
  },
  addEventListener(name, fn) {if (name === "click") documentClick = fn;},
};
global.window = {
  addEventListener(name, fn) {if (name === "hashchange") hashChange = fn;},
  Plotly: {
    newPlot(node, data, layout) {node._fullLayout = layout; node.data = data; return Promise.resolve();},
    restyle(node, update) {
      if (update.visible) {
        node.data.forEach((trace, i) => {trace.visible = update.visible[i];});
        return Promise.resolve();
      }
      const trace = node.data[0];
      [trace.header.values] = update["header.values"];
      [trace.cells.values] = update["cells.values"];
      [trace.cells.fill.color] = update["cells.fill.color"];
      return Promise.resolve();
    },
    update(node, ...args) {
      updates.push([node, ...args]);
      if (args[0]?.["cells.values"]) node.data[0].cells.values = args[0]["cells.values"].map(c => c.slice());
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
                          figureAnchor: key, ...extra}, events: {}, on(name, fn) {this.events[name] = fn;},
                parentNode: {insertBefore(el) {this.firstControl = el;}}};
  figures[key] = figure;
  nodes.push(node);
  return node;
};
SETUP
SCRIPT
BODY
'''.replace("SCRIPT", script).replace("FRAGMENT", json.dumps(fragment)).replace("SETUP", setup).replace("BODY", body)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
