"""Execute the embedded JavaScript with a small DOM/Plotly contract harness."""

import json
import re
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from f1_explorer.visualizations.qualifying_attack import build_attack_figure, compute_attacks
from f1_explorer.visualizations.report import SessionReport
from tests.report_runtime_helpers import pair_gap_figure_json, report_script as _report_script, run_runtime


@pytest.mark.parametrize("axis_range,values", [([94.5, 79.5], [80, 90, 120]),
                                                ([60, 0], [0, 5, 120]),
                                                ([60, 0], [0, 5, 20]),
                                                ([1, 4], [1, 2, 4])])
def test_slider_initialization_relayout_and_portable_image(tmp_path, axis_range, values):
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name="Sprint"), tmp_path).write().read_text()
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    fixture = json.dumps({"data": [{"type": "scatter", "mode": "lines", "y": values}],
                          "layout": {"yaxis": {"range": axis_range}}})
    harness = r'''
const assert = require("node:assert/strict");
const figure = FIXTURE;
const descending = figure.layout.yaxis.range[0] > figure.layout.yaxis.range[1];
const events = {};
let controls, imageHandler, opened;
const node = {
  dataset: {plotlySource: "source", reportSection: "Race"},
  parentNode: {insertBefore(value) { controls = value; }},
  on(name, handler) { (events[name] ||= []).push(handler); },
};
const image = {src: "data:image/png;base64,aGVsbG8=", addEventListener(name, fn) {imageHandler = fn;}};
global.document = {
  getElementById() {return {textContent: JSON.stringify(figure)};},
  querySelectorAll(selector) {return selector === ".zoomable-image" ? [image] : [node];},
  createElement() {
    const output = {};
    let inputs;
    return {
      set innerHTML(html) {
        inputs = [...html.matchAll(/<input ([^>]+)>/g)].map(match => {
          const input = Object.fromEntries([...match[1].matchAll(/([\w-]+)="([^"]*)"/g)].map(m => [m[1],m[2]]));
          input.addEventListener = (name, fn) => input.handler = fn;
          return input;
        });
      },
      querySelectorAll() {return inputs;},
      querySelector() {return output;},
    };
  },
};
global.window = {
  open(url, target, features) {opened = {url, target, features};},
  Plotly: {
    newPlot(node, data, layout) {
      node._fullLayout = layout;
      return Promise.resolve();
    },
    relayout(node, update) {
      if (update["yaxis.range"]) node._fullLayout.yaxis.range = update["yaxis.range"];
      for (const callback of events.plotly_relayout || []) callback(update);
      return Promise.resolve();
    },
  },
};
const realSetTimeout = global.setTimeout;
global.setTimeout = () => 1;
SCRIPT
Promise.resolve().then(async () => {
  const inputs = controls.querySelectorAll();
  assert.deepEqual(inputs.map(input => input["aria-label"]), ["Y minimum", "Y maximum"]);
  assert.deepEqual(inputs.map(input => Number(input.value)), [...figure.layout.yaxis.range].sort((a,b)=>a-b));
  inputs[0].value = "10";
  inputs[1].value = "30";
  inputs[0].handler();
  assert.deepEqual(node._fullLayout.yaxis.range, descending ? [30,10] : [10,30]);
  window.Plotly.relayout(node, {"yaxis.range": [22,11]});
  assert.deepEqual(inputs.map(input => Number(input.value)), [11,22]);
  imageHandler();
  assert.ok(opened.url.startsWith("blob:"));
  assert.equal(await (await fetch(opened.url)).text(), "hello");
  assert.equal(opened.features, "noopener,noreferrer");
  URL.revokeObjectURL(opened.url);
}).catch(error => { console.error(error); process.exitCode = 1; });
'''.replace("FIXTURE", fixture).replace("SCRIPT", script)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "kind,trace_kind,section,expect_map,expect_sliders",
    [
        ("trackMap", None, "Race", True, False),
        ("qualifyingTrackMap", None, "Telemetry", True, False),
        ("trackMapComparison", None, "Race", True, False),
        ("telemetryComparison", None, "Race", False, False),
        (None, "trackMapComparison", "Telemetry", False, True),
    ],
)
def test_layout_kind_selects_map_and_range_controls(
    tmp_path, kind, trace_kind, section, expect_map, expect_sliders
):
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name="Race"), tmp_path).write().read_text()
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    fixture = json.dumps({
        "figure": {
            "data": [{"type": "scatter", "mode": "lines", "y": [1, 2],
                      "meta": {"f1ExplorerKind": trace_kind}}],
            "layout": {"meta": {"f1ExplorerKind": kind},
                       "yaxis": {"scaleanchor": "x", "scaleratio": 1} if expect_map else {}},
        },
        "section": section, "expectMap": expect_map, "expectSliders": expect_sliders,
    })
    harness = r'''
const assert = require("node:assert/strict");
const {figure, section, expectMap, expectSliders} = FIXTURE;
let controls;
const node = {
  dataset: {plotlySource: "source", reportSection: section},
  parentNode: {insertBefore(element) { controls = element; }},
  on() {},
};
global.document = {
  getElementById() { return {textContent: JSON.stringify(figure, null, 2)}; },
  querySelectorAll(selector) { return selector === ".zoomable-image" ? [] : [node]; },
  createElement() { return {querySelectorAll() {return [];}, querySelector() {return {};}}; },
};
global.window = {Plotly: {
  newPlot(node, data, layout, options) {
    node._fullLayout = layout;
    node.options = options;
    return Promise.resolve();
  },
}};
SCRIPT
Promise.resolve().then(() => {
  const layout = node._fullLayout;
  assert.equal(Boolean(layout.xaxis?.rangeslider?.visible), expectSliders);
  assert.equal(controls?.className === "y-range-controls", expectSliders);
  assert.equal(node.options.scrollZoom, expectMap);
  if (expectMap) {
    assert.equal(layout.yaxis.scaleanchor, "x");
    assert.equal(layout.yaxis.scaleratio, 1);
  }
}).catch(error => {console.error(error); process.exitCode=1;});
'''.replace("FIXTURE", fixture).replace("SCRIPT", script)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("channels", ["both", "split", "gear_only", "speed_only", "none"])
def test_track_map_keeps_driver_and_metric_selection(tmp_path, channels):
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name="Qualifying"), tmp_path).write().read_text()
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    harness = r'''
const assert = require("node:assert/strict");
const channels = CHANNELS;
const drivers = [{number: "1", label: "D1"}, {number: "2", label: "D2"}];
const available = channels === "both" ? [["1","Speed"],["1","nGear"],["2","Speed"],["2","nGear"]] :
  channels === "split" ? [["1","Speed"],["2","nGear"]] :
  channels === "gear_only" ? [["2","nGear"]] : channels === "speed_only" ? [["1","Speed"]] : [];
const figure = {data: available.map(([driverNumber,metric]) => ({type:"scattergl", mode:"lines+markers",
  meta: {driverNumber,metric}, visible: metric === "Speed" && driverNumber === "1"})),
  layout: {meta:{f1ExplorerKind:"trackMapComparison", drivers, selectedDriver: channels === "gear_only" || channels === "none" ? null : "1", selectedMetric:"Speed"}}};
const events = {};
const node = {dataset:{plotlySource:"source"}, on(name,fn) {events[name]=fn;}};
global.document = {
  getElementById() {return {textContent:JSON.stringify(figure)};},
  querySelectorAll(selector) {return selector === ".zoomable-image" ? [] : [node];},
};
global.window = {Plotly: {
  newPlot(node,data,layout,options) {
    assert.equal(options.scrollZoom, true);
    assert.equal(layout.xaxis, undefined); // No line-chart range slider.
    node.data=data; node.layout=layout; return Promise.resolve();
  },
  update(node,data,layout) {
    node.data.forEach((trace,i) => trace.visible=data.visible[i]);
    Object.assign(node.layout,layout);
    return Promise.resolve();
  },
}};
SCRIPT
Promise.resolve().then(() => {
  const click = (choice) => events.plotly_buttonclicked({button:{args:[choice]}});
  const check = (number, metric) => {
    assert.deepEqual(node.data.filter(trace => trace.visible).map(trace => trace.meta),
      number ? [{driverNumber:number, metric}] : []);
    const label = metric === "Speed" ? "速度" : "ギア";
    assert.equal(node.layout["title.text"], `${label} — ${number ? "D" + number : "有効なデータなし"}`);
    assert.equal(node.layout["updatemenus[0].active"], metric === "Speed" ? 0 : 1);
    const buttons = node.layout["updatemenus[1].buttons"];
    const candidates = available.filter(pair => pair[1] === metric).map(pair => pair[0]);
    assert.deepEqual(buttons.map(button => button.args[0].driverNumber), candidates);
    assert.ok(buttons.every(button => button.execute === false));
    assert.equal(node.layout["updatemenus[1].active"], candidates.indexOf(number));
  };
  if (channels === "both") {
    click({driverNumber:"2"}); check("2","Speed");
    click({metric:"nGear"}); check("2","nGear");
    click({driverNumber:"1"}); check("1","nGear");
    click({metric:"Speed"}); check("1","Speed");
  } else {
    click({metric:"nGear"});
    check(channels === "split" || channels === "gear_only" ? "2" : null,"nGear");
    click({metric:"Speed"});
    check(channels === "split" || channels === "speed_only" ? "1" : null,"Speed");
  }
}).catch(error => {console.error(error); process.exitCode=1;});
'''.replace("CHANNELS", json.dumps(channels)).replace("SCRIPT", script)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_telemetry_tab_updates_replace_previous_axis_state():
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")

    from telemetry_helpers import build, make_session

    session, _, frames = make_session()
    populated = build(session).to_plotly_json()["layout"]["updatemenus"][0]["buttons"]
    for frame in frames:
        for channel in ("Speed", "Throttle", "Brake", "nGear", "Time"):
            del frame[channel]
    missing = build(session).to_plotly_json()["layout"]["updatemenus"][0]["buttons"]
    harness = r"""
const assert = require("node:assert/strict");
const fixture = FIXTURE;
let state = {}, visible;
function apply(button) {
  Object.assign(state, button.args[1]);
  visible = button.args[0].visible;
  assert.equal(state["yaxis.autorange"], false);
}
for (const index of [4, 1, 3, 2, 0]) {
  const button = fixture.populated[index];
  apply(button);
  assert.equal(state["yaxis.tickmode"], [3,4].includes(index) ? "array" : "auto");
  if (![3,4].includes(index)) assert.equal(state["yaxis.tickvals"], null);
  assert.equal(state["yaxis.ticktext"], null);
  assert(visible.some(Boolean));
  assert.equal(state["title.text"], button.label);
  assert(state["yaxis.title.text"]);
}
for (let index = 0; index < 5; index++) {
  apply(fixture.missing[index]);
  assert(state["title.text"].includes("欠測"));
  assert(!visible.some(Boolean));
  apply(fixture.populated[index]);
  assert.equal(state["title.text"], fixture.populated[index].label);
  assert(visible.some(Boolean));
}
""".replace("FIXTURE", json.dumps({"populated": populated, "missing": missing}))
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind", ["practiceBest", "qualifyingBest"])
def test_best_comparison_switches_units_and_range_after_sector_change(tmp_path, kind):
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    import pandas as pd

    from f1_explorer.visualizations.practice_comparison import make_practice_best
    from f1_explorer.visualizations.qualifying_best import make_qualifying_best

    session = SimpleNamespace(name="Practice 1" if kind == "practiceBest" else "Qualifying",
                              laps=pd.DataFrame({
                                  "Driver": ["AAA", "BBB"], "IsAccurate": [True, True],
                                  "LapTime": pd.to_timedelta([90, 91], unit="s"),
                                  "Sector1Time": pd.to_timedelta([20, 21], unit="s"),
                                  "Sector2Time": pd.to_timedelta([30, 30], unit="s"),
                                  "Sector3Time": pd.to_timedelta([40, 40], unit="s"),
                              }))
    figure = (make_practice_best(session) if kind == "practiceBest"
              else make_qualifying_best(session, periods=[]))
    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(session, tmp_path).write().read_text()
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    harness = r"""
const assert = require("node:assert/strict");
const figure = FIXTURE;
const events = {};
const node = {dataset: {}, on(name, fn) {events[name] = fn;}};
global.document = {
  getElementById() {return {textContent: JSON.stringify(figure)};},
  querySelectorAll(selector) {return selector === ".zoomable-image" ? [] : [node];},
};
global.window = {Plotly: {
  async newPlot(node, data) {node.data = data;},
  update(node, traces, layout) {
    node.visible = traces.visible;
    node.axis = layout;
    if (traces.y) traces.y.forEach((y, i) => {node.data[i].y = y;});
  },
}};
SCRIPT
Promise.resolve().then(() => {
  const [metrics, modes] = figure.layout.updatemenus;
  function click(button) {
    if (button.execute !== false) window.Plotly.update(node, ...button.args);
    events.plotly_buttonclicked({button});
  }
  click(modes.buttons[1]);
  click(metrics.buttons[1]);
  assert.deepEqual(node.visible, [true, false, true]);
  assert.equal(node.axis["updatemenus[1].active"], 0);
  assert.equal(node.axis["yaxis.title.text"], "Time [s]");
  click(modes.buttons[1]);
  assert.deepEqual(node.visible, [false, true, true]);
  assert.equal(node.axis["yaxis.title.text"], "Best time ratio [%]");
  assert.deepEqual(node.axis["yaxis.range"], [98.95, 106.05]);
  click(modes.buttons[0]);
  assert.equal(node.axis["yaxis.title.text"], "Time [s]");
  assert.deepEqual(node.axis["yaxis.range"], [19.79, 21.21]);
}).catch(error => {console.error(error); process.exitCode = 1;});
""".replace("FIXTURE", figure.to_json()).replace("SCRIPT", script)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_race_pace_menu_variants_keep_sorted_table_values(tmp_path):
    """Switching alignment/traffic menus must not reset table sort state."""
    setup = r'''
const header = ["車両", "Stint", "コンパウンド", "採用周回数", "中央値 [s]", "ベスト [s]", "ばらつき (IQR [s])", "基準車との差 [s]"];
const first = [
  ["VER (1)", "NOR (2)"], ["1", "1"], ["SOFT", "SOFT"], ["2", "2"],
  ["93.000", "90.000"], ["93.000", "90.000"], ["0.000", "0.000"], ["+3.000", "+0.000"],
];
const second = [
  ["VER (1)", "NOR (2)"], ["1", "1"], ["SOFT", "SOFT"], ["1", "1"],
  ["93.000", "91.000"], ["93.000", "91.000"], ["0.000", "0.000"], ["+2.000", "+0.000"],
];
const figure = {
  data: [{type: "table", header: {values: header},
          cells: {values: first, fill: {color: [["#fff","#fff"],["#fff","#fff"],["#fff","#fff"],["#fff","#fff"],["#fff","#fff"],["#fff","#fff"],["#fff","#fff"],["#fff","#fff"]]}}}],
  layout: {
    meta: {f1ExplorerKind: "racePace"},
    updatemenus: [{buttons: [
      {label: "条件A", method: "update", args: [{"cells.values": [first]}]},
      {label: "条件B", method: "update", args: [{"cells.values": [second]}]},
    ]}],
  },
};
addNode("pace", figure);
'''
    body = r'''
(async () => {
  await Promise.resolve();
  const node = nodes[0];
  intersect(node);
  await Promise.resolve();
  const menu = node._fullLayout.updatemenus[0];
  const controls = node.parentNode.firstControl;
  const select = controls.children[0].children[0];
  const click = index => clickMenu(node, 0, index);
  click(1);
  assert.deepEqual(node.data[0].cells.values, second);
  select.value = "4";
  select.change();
  assert.deepEqual(node.data[0].cells.values[0], ["NOR (2)", "VER (1)"]);
  assert.deepEqual(node.data[0].cells.values[4], ["91.000", "93.000"]);
  click(0);
  assert.deepEqual(node.data[0].cells.values[0], ["NOR (2)", "VER (1)"]);
  assert.deepEqual(node.data[0].cells.values[4], ["90.000", "93.000"]);
  // The button payload itself is kept sorted, so CSV export matches the view.
  assert.deepEqual(menu.buttons[0].args[0]["cells.values"][0][4], ["90.000", "93.000"]);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)


def test_tire_pace_trend_variant_menu_keeps_sorted_table_values(tmp_path):
    header = ["車両", "Stint", "コンパウンド", "実ラップ範囲", "標本数", "傾き [s/lap]", "95%信頼区間 [s/lap]", "除外周数"]
    first = [["VER (1)"], ["1"], ["SOFT"], ["2–6"], ["5"], ["+0.100"], ["[+0.080, +0.120]"], ["1"]]
    second = [["VER (1)"], ["1"], ["SOFT"], ["2–6"], ["4"], ["+0.085"], ["[+0.070, +0.100]"], ["2"]]
    setup = r'''
const header = HEADER_JSON;
const first = FIRST_JSON;
const second = SECOND_JSON;
const figure = {
  data: [{type: "table", header: {values: header},
          cells: {values: first, fill: {color: [["white"]]}}}],
  layout: {
    meta: {f1ExplorerKind: "tirePaceTrend"},
    updatemenus: [{buttons: [
      {label: "基本除外のみ", method: "update", args: [{"cells.values": [first]}]},
      {label: "基本除外＋トラフィック推定除外", method: "update", args: [{"cells.values": [second]}]},
    ], active: 0}],
  },
};
addNode("trend", figure, {figureAnchor: "r-20"});
'''
    setup = (setup.replace("HEADER_JSON", json.dumps(header, ensure_ascii=False))
                  .replace("FIRST_JSON", json.dumps(first, ensure_ascii=False))
                  .replace("SECOND_JSON", json.dumps(second, ensure_ascii=False)))
    body = r'''
(async () => {
  await Promise.resolve();
  const node = nodes[0];
  intersect(node);
  await Promise.resolve();
  const menu = node._fullLayout.updatemenus[0];
  const controls = node.parentNode.firstControl;
  const select = controls.children[0].children[0];
  const click = index => clickMenu(node, 0, index);
  click(1);
  assert.deepEqual(node.data[0].cells.values[4], ["4"]);
  assert.deepEqual(node.data[0].cells.values[5], ["+0.085"]);
  assert.match(location.hash, /tab=r-20:0:1/);
  select.value = "5";
  select.change();
  assert.deepEqual(menu.buttons[1].args[0]["cells.values"][0][5], ["+0.085"]);
  click(0);
  assert.deepEqual(node.data[0].cells.values[4], ["5"]);
  assert.deepEqual(node.data[0].cells.values[5], ["+0.100"]);
  assert.match(location.hash, /tab=r-20:0:0/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)


def test_undercut_variant_menu_keeps_sorted_table_values(tmp_path):
    header = ["車両A", "車両B", "停止間隔 [lap]", "交換前 A−B [s]", "相対変化 [s]", "判定"]
    wide = [["VER (1)"], ["NOR (2)"], ["4"], ["+0.500"], ["+3.000"], ["B前進（オーバーカット）"]]
    narrow = [["VER (1)"], ["NOR (2)"], ["1"], ["+0.500"], ["-1.000"], ["A前進（アンダーカット）"]]
    setup = r'''
const header = HEADER_JSON;
const wide = WIDE_JSON;
const narrow = NARROW_JSON;
const figure = {
  data: [{type: "table", header: {values: header},
          cells: {values: wide, fill: {color: [["white"]]}}}],
  layout: {
    meta: {f1ExplorerKind: "undercut"},
    updatemenus: [{buttons: [
      {label: "停止間隔 2周以内", method: "update", args: [{"cells.values": [narrow]}]},
      {label: "停止間隔 4周以内", method: "update", args: [{"cells.values": [wide]}]},
    ], active: 1}],
  },
};
addNode("undercut", figure, {figureAnchor: "r-21"});
'''
    setup = (setup.replace("HEADER_JSON", json.dumps(header, ensure_ascii=False))
                  .replace("WIDE_JSON", json.dumps(wide, ensure_ascii=False))
                  .replace("NARROW_JSON", json.dumps(narrow, ensure_ascii=False)))
    body = r'''
(async () => {
  await Promise.resolve();
  const node = nodes[0];
  intersect(node);
  await Promise.resolve();
  const click = index => clickMenu(node, 0, index);
  click(0);
  assert.deepEqual(node.data[0].cells.values[4], ["-1.000"]);
  assert.match(location.hash, /tab=r-21:0:0/);
  click(1);
  assert.deepEqual(node.data[0].cells.values[4], ["+3.000"]);
  assert.match(location.hash, /tab=r-21:0:1/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)


def test_qualifying_attack_menu_sort_and_csv_use_the_generated_figure(tmp_path):
    def lap(number, name, lap_number, seconds, deleted=False):
        third = pd.Timedelta(seconds=seconds / 3)
        return {"DriverNumber": str(number), "Driver": name, "LapNumber": lap_number,
                "LapTime": pd.Timedelta(seconds=seconds), "Sector1Time": third, "Sector2Time": third,
                "Sector3Time": third, "Deleted": deleted, "IsAccurate": True}

    q1 = pd.DataFrame([
        lap(1, "VER", 1, 81), lap(1, "VER", 2, 80),
        lap(4, "NOR", 1, 80.1), lap(4, "NOR", 2, 80.05, deleted=True),
        lap(16, "LEC", 1, 80.5), lap(16, "LEC", 2, 80.2),
    ])
    q2 = pd.DataFrame([lap(1, "VER", 3, 79.6), lap(4, "NOR", 3, 79.5)])
    figure = build_attack_figure(compute_attacks([("Q1", q1), ("Q2", q2), ("Q3", None)], None, 22, {}))
    setup = "addNode('attack', " + figure.to_json() + ", {figureAnchor: 'q-27'});"
    body = r'''
(async () => {
  await Promise.resolve();
  const node = nodes[0];
  intersect(node);
  await Promise.resolve();
  const cars = () => node.data[0].cells.values[1];
  const controls = node.parentNode.firstControl;
  const select = controls.children[0].children[0];
  const sort = column => {select.value = String(column); select.change();};
  assert.deepEqual(cars(), ["VER (1)", "NOR (4)", "LEC (16)"]);

  // A deleted final attack is not a measured improvement: last in both directions.
  sort(8);
  assert.deepEqual(node.data[0].cells.values[8], ["+0.300", "+1.000", "削除"]);
  assert.equal(node.data[0].cells.fill?.color, undefined);
  controls.children[1].click();
  assert.deepEqual(node.data[0].cells.values[8], ["+1.000", "+0.300", "削除"]);

  // Sorting, switching, and clearing the sort restores the segment order.
  sort(1);
  clickMenu(node, 0, 1);
  assert.deepEqual(cars(), ["VER (1)", "NOR (4)"]);
  assert.match(location.hash, /tab=q-27:0:1/);
  sort(-1);
  assert.deepEqual(cars(), ["NOR (4)", "VER (1)"]);
  let blob;
  URL.createObjectURL = value => {blob = value; return "blob:test";};
  controls.children[2].click();
  const lines = (await blob.text()).trim().split("\r\n");
  assert.deepEqual(lines.slice(1).map(line => line.split(",")[1]), ["NOR (4)", "VER (1)"]);
  clickMenu(node, 0, 0);
  assert.deepEqual(cars(), ["VER (1)", "NOR (4)", "LEC (16)"]);
  assert.match(location.hash, /tab=q-27:0:0/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body, session_name="Qualifying")


def test_pair_gap_menus_update_signed_gap_events_and_missing_reasons(tmp_path):
    setup = "const figure = " + pair_gap_figure_json() + ";\naddNode('pair', figure);"
    body = r'''
(async () => {
  await Promise.resolve();
  const node = nodes[0];
  intersect(node);
  await Promise.resolve();
  const click = (menuIndex, buttonIndex) => clickMenu(node, menuIndex, buttonIndex);
  assert.deepEqual(node.data[0].y, [-1, -1, -1, -1]);
  assert.deepEqual(node.data[1].x, [2, 3]);  // pit markers for VER
  assert.deepEqual(node.data[6].x, []);

  click(1, 2);  // B = LEC (3)
  assert.equal(node.data[0].name, "VER (1) − LEC (3)");
  assert.deepEqual(node.data[0].y, [-5, -5, -5, null]);
  assert.deepEqual(node.data[6].x, [4]);
  assert.deepEqual(node.data[6].customdata, [["missing_comparison"]]);
  assert.match(location.hash, /tab=pair:1:2/);
  // Missing/zero-y event markers stay on axis after switching pairs.
  assert.ok(updates.some(([target, , layout]) => target === node &&
    layout["yaxis.range"] && layout["yaxis.range"][0] <= 0 && layout["yaxis.range"][1] >= 0));

  // Choosing A = LEC while B = LEC auto-swaps B back to VER (1).
  click(0, 2);
  assert.equal(node.data[0].name, "LEC (3) − VER (1)");
  assert.deepEqual(node.data[0].y, [5, 5, 5, null]);
  assert.deepEqual(node.data[6].x, [4]);
  assert.deepEqual(node.data[6].customdata, [["missing_own_record"]]);
  assert.match(location.hash, /tab=pair:0:2/);
  assert.match(location.hash, /tab=pair:1:0/);
  const applied = updates.filter(([target, , layout]) =>
    target === node && layout["title.text"] && layout["updatemenus[1].active"] === 0);
  assert.ok(applied.length >= 1);

  click(1, 1);
  assert.equal(node.data[0].name, "LEC (3) − NOR (2)");
  assert.deepEqual(node.data[0].y, [4, 4, 4, null]);
  assert.match(location.hash, /tab=pair:1:1/);
  // Y-range sliders follow the selected pair's bounds instead of keeping stale limits.
  const inputs = node.parentNode.firstControl.querySelectorAll("input");
  assert.ok(Number(inputs[0].min) >= -0.5 && Number(inputs[1].max) <= 4.5,
    `slider bounds ${inputs[0].min}..${inputs[1].max}`);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)


@pytest.mark.parametrize("header, label", [("ALT", "#7 ALT"), ("#7", "#7")])
def test_race_laptime_driver_and_team_selection_syncs_lazy_figures(tmp_path, header, label):
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for the embedded JavaScript test")
    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = SessionReport(SimpleNamespace(name="Sprint"), tmp_path).write().read_text()
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    harness = r'''
const assert = require("node:assert/strict");
const headers = ["Lap", "DUP", "DRIVER_HEADER", "DUP"];
const values = [["1", "2"], ["80.0<br>(5.000<br>85.000)", "81"], ["82", ""], ["83", "84"]];
const colors = [["grey","grey"], ["red","red"], ["yellow","grey"], ["white","white"]];
const table = {type:"table", header:{values:headers}, cells:{values, fill:{color:colors}}};
const fixtures = {
  chart: {
    data: ["1", "44"].map(number => ({type:"scatter", mode:"markers", name:"DUP", number})),
    layout:{meta:{f1ExplorerKind:"raceLapTime", driverNumbers:["1","44"],
                  driverNames:["DUP","DUP"], driverTeams:[null,"Team A"]}},
  },
  table: {
    data:[table],
    layout:{meta:{f1ExplorerKind:"raceLapTimeTable", driverNumbers:["44","7","1"],
                  driverNames:headers.slice(1), driverTeams:["Team A","Team A",null]}},
  },
  other: {data:[table], layout:{}},
};
const nodes = Object.keys(fixtures).map(key => ({
  dataset:{plotlySource:key, figureKind:fixtures[key].layout.meta?.f1ExplorerKind}, on(){},
}));
const [chartNode, tableNode, otherNode] = nodes;
const host = {children:[], append(el) {this.children.push(el);}};
global.document = {
  getElementById(key) {
    return key === "race-driver-filter" ? host : {textContent:JSON.stringify(fixtures[key])};
  },
  querySelectorAll(selector) {return selector === "[data-plotly-source]" ? nodes : [];},
  createElement(tag) {
    return {tag, children:[], append(...items) {this.children.push(...items);},
            addEventListener(name, fn) {this[name] = fn;}};
  },
};
global.window = {Plotly:{
  newPlot(node, data) {node.data = data; return Promise.resolve();},
  restyle(node, update, indices) {
    if (node === chartNode) {
      node.data.forEach((trace, i) => {trace.visible = update.visible[i];});
      return;
    }
    assert.equal(node, tableNode);
    assert.deepEqual(indices, [0]);
    const trace = node.data[0];
    [trace.header.values] = update["header.values"];
    [trace.cells.values] = update["cells.values"];
    [trace.cells.fill.color] = update["cells.fill.color"];
  },
}};
let intersect;
global.IntersectionObserver = window.IntersectionObserver = class {
  constructor(callback) {intersect = target => callback([{target, isIntersecting:true}]);}
  observe() {}
  unobserve() {}
};
SCRIPT
(async () => {
  assert.equal(host.children.length, 1);
  const elements = host.children[0].children;
  const labels = elements.flatMap(el => el.children).filter(el => el.tag === "label");
  const inputs = new Map(labels.map(label => [label.children[0].value, label.children[0]]));
  const hint = elements.find(el => el.tag === "p");
  const click = text => elements.find(el => el.textContent === text).click();
  const toggle = key => {
    const input = inputs.get(key);
    input.checked = !input.checked;
    input.change();
  };
  const team = inputs.get("Team A");
  assert.deepEqual(labels.map(label => label.children[1].trim()).sort(),
                   ["Team A", "#44 DUP", "DRIVER_LABEL", "#1 DUP"].sort());
  assert.ok([...inputs.values()].every(input => input.checked));
  toggle("Team A");
  assert.equal(chartNode.data, undefined);
  intersect(chartNode);
  intersect(otherNode);
  await Promise.resolve();
  assert.deepEqual(chartNode.data.map(trace => trace.visible), [true, false]);
  assert.deepEqual(chartNode.data.map(trace => trace.name), ["#1 DUP", "#44 DUP"]);
  toggle("44");
  assert.equal(team.indeterminate, true);
  assert.equal(tableNode.data, undefined);
  intersect(tableNode);
  await Promise.resolve();
  function check(columns) {
    const trace = tableNode.data[0];
    assert.deepEqual(chartNode.data.map(t => t.number), ["1","44"]);
    assert.deepEqual(chartNode.data.map(t => t.visible), [columns.includes(3), columns.includes(1)]);
    assert.deepEqual(["44","7","1"].map(n => inputs.get(n).checked), [1,2,3].map(i => columns.includes(i)));
    assert.deepEqual(trace.header.values, columns.map(i => ["Lap","#44 DUP","DRIVER_HEADER","#1 DUP"][i]));
    assert.deepEqual(trace.cells.values, columns.map(i => values[i]));
    assert.deepEqual(trace.cells.fill.color, columns.map(i => colors[i]));
    assert.equal(hint.hidden, columns.length !== 1);
  }
  check([0,1,3]);
  toggle("44"); check([0,3]);
  toggle("1"); check([0]);
  toggle("7"); check([0,2]);
  click("全解除"); check([0]);
  assert.match(hint.textContent, /選択/);
  toggle("Team A"); check([0,1,2]);
  assert.equal(team.indeterminate, false);
  assert.equal(team.checked, true);
  click("全選択"); check([0,1,2,3]);
  chartNode.data[0].visible = "legendonly";
  assert.equal(inputs.get("1").checked, true);
  toggle("7"); check([0,1,3]);
  assert.deepEqual(otherNode.data, [table]);
})().catch(error => {console.error(error); process.exitCode=1;});
'''.replace("DRIVER_HEADER", header).replace("DRIVER_LABEL", label).replace("SCRIPT", script)
    result = subprocess.run(["node", "-"], input=harness, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


