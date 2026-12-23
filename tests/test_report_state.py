"""Tests for reusable report state encoded in the URL fragment."""

from __future__ import annotations

from pathlib import Path

from tests.report_runtime_helpers import run_runtime


def test_anchorless_fragment_and_anchor_navigation(tmp_path: Path) -> None:
    setup = r'''
const chart = addNode("chart", {
  data: ["7", "44"].map(number => ({type: "scatter", mode: "markers", number})),
  layout: {meta: {f1ExplorerKind: "raceLapTime", driverNumbers: ["7", "44"],
                  driverNames: ["ALT", "HAM"], driverTeams: [null, "Team A"]}},
});
'''
    body = r'''
(async () => {
  intersect(chart);
  await Promise.resolve();
  const labels = host.children[0].children.flatMap(el => el.children).filter(el => el.tag === "label");
  const inputs = new Map(labels.map(label => [label.children[0].value, label.children[0]]));
  assert.deepEqual(["7", "44"].map(number => inputs.get(number).checked), [false, true]);
  assert.deepEqual(chart.data.map(trace => trace.visible), [false, true]);
  documentClick({target: {closest: () => ({getAttribute: () => "#anchor-target"})},
                 preventDefault() {}});
  assert.equal(historyCalls.at(-1)[0], "push");
  assert.match(location.hash, /^#anchor-target&drivers=44/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body, "#drivers=44&lap=S1")


def test_malformed_fragment_encoding_does_not_abort_runtime(tmp_path: Path) -> None:
    setup = r'''
const chart = addNode("chart", {
  data: ["7", "44"].map(number => ({type: "scatter", mode: "markers", number})),
  layout: {meta: {f1ExplorerKind: "raceLapTime", driverNumbers: ["7", "44"],
                  driverNames: ["ALT", "HAM"], driverTeams: [null, null]}},
});
'''
    body = r'''
(async () => {
  intersect(chart);
  await Promise.resolve();
  assert.deepEqual(chart.data.map(trace => trace.visible), [false, true]);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body, "#%E0%A4%A&drivers=44")


def test_hashchange_reapplies_sort_tabs_and_lap(tmp_path: Path) -> None:
    setup = r'''
const gap = addNode("gap", {
  data: [{type: "table", header: {values: ["Lap", "VER"]},
          cells: {values: [["1", "2", "3"], ["85", "86", "87"]],
                  fill: {color: [["white", "white", "white"], ["red", "red", "red"]]}}}],
  layout: {meta: {f1ExplorerKind: "gapTable"}},
}, {figureAnchor: "r-04"});
const best = addNode("best", {
  data: [{type: "bar", y: [85, 86]}, {type: "table", header: {values: ["順位"]}, cells: {values: [[1, 2]]}}],
  layout: {meta: {f1ExplorerKind: "practiceBest"}, updatemenus: [
    {buttons: [
      {label: "ラップ", args: [{"y": [85, 86]}, {}]},
      {label: "S1", args: [{"y": [20, 21]}, {}]},
    ], active: 0},
    {buttons: [
      {label: "タイム", execute: false, args: [{"visible": [true, false, true]}, {"yaxis.title.text": "Time [s]"}]},
      {label: "最速比率", execute: false, args: [{"visible": [false, true, true]}, {"yaxis.title.text": "Best [%]"}]},
    ], active: 0},
  ]},
}, {figureAnchor: "p-01"});
'''
    body = r'''
(async () => {
  intersect(gap);
  intersect(best);
  await Promise.resolve();
  location.hash = "#r-04&sort=r-04:1:desc&tab=p-01:1:1&lap=S1";
  hashChange();
  assert.deepEqual(gap.data[0].cells.values[0], ["3", "2", "1"]);
  assert.deepEqual(gap.data[0].cells.values[1], ["87", "86", "85"]);
  const controls = gap.parentNode.firstControl;
  assert.equal(controls.children[0].children[0].value, "1");
  assert.equal(controls.children[1].textContent, "降順");
  assert(updates.some(([node, data]) => node === best && data.y && data.y[0] === 20));
  assert(updates.some(([node, data, layout]) => node === best && data.visible &&
                      data.visible[1] === true && layout["updatemenus[1].active"] === 1));
  assert.equal(historyCalls.length, 0);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)


def test_execute_false_buttons_are_restored(tmp_path: Path) -> None:
    setup = r'''
const best = addNode("best", {
  data: [{type: "bar", y: [85, 86]}, {type: "bar", y: [100, 101]}, {type: "table"}],
  layout: {meta: {f1ExplorerKind: "practiceBest"}, updatemenus: [
    {buttons: [{label: "ラップ", args: [{"y": [85, 86]}, {}]}], active: 0},
    {buttons: [
      {label: "タイム", execute: false, args: [{"visible": [true, false, true]}, {"yaxis.title.text": "Time [s]"}]},
      {label: "最速比率", execute: false, args: [{"visible": [false, true, true]}, {"yaxis.title.text": "Best [%]"}]},
    ], active: 0},
  ]},
}, {figureAnchor: "p-01"});
const tele = addNode("tele", {
  data: [{type: "scattergl", meta: {driverNumber: "1", metric: "Speed"}, visible: true},
         {type: "scattergl", meta: {driverNumber: "2", metric: "Speed"}, visible: false},
         {type: "scattergl", meta: {driverNumber: "2", metric: "nGear"}, visible: false}],
  layout: {meta: {f1ExplorerKind: "trackMapComparison",
                  drivers: [{number: "1", label: "D1"}, {number: "2", label: "D2"}],
                  selectedDriver: "1", selectedMetric: "Speed"},
           updatemenus: [
             {buttons: [
               {label: "速度", execute: false, args: [{"metric": "Speed"}]},
               {label: "ギア", execute: false, args: [{"metric": "nGear"}]},
             ], active: 0},
             {buttons: [
               {label: "D1", execute: false, args: [{"driverNumber": "1"}]},
               {label: "D2", execute: false, args: [{"driverNumber": "2"}]},
             ], active: 0},
           ]},
}, {figureAnchor: "tele"});
'''
    body = r'''
(async () => {
  intersect(best);
  intersect(tele);
  await Promise.resolve();
  assert(updates.some(([node, data, layout]) => node === best && data.visible &&
                      data.visible[1] === true && layout["updatemenus[1].active"] === 1));
  assert(updates.some(([node, data, layout]) => node === tele && data.visible &&
                      data.visible[2] === true && layout["updatemenus[0].active"] === 1));
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body, "#p-01&tab=p-01:1:1&tab=tele:0:1")


def test_sorting_handles_annotated_numeric_cells(tmp_path: Path) -> None:
    setup = r'''
const gap = addNode("gap", {
  data: [{type: "table", header: {values: ["Lap", "Q1"]},
          cells: {values: [["1", "2", "3"],
                           ["100.123<br>(S1)", "85.300<br>(S1)", "90.000<br>(S1)"]],
                  fill: {color: [["white", "white", "white"], ["red", "red", "red"]]}}}],
  layout: {meta: {f1ExplorerKind: "gapTable"}},
}, {figureAnchor: "r-04"});
'''
    body = r'''
(async () => {
  intersect(gap);
  await Promise.resolve();
  const controls = gap.parentNode.firstControl;
  const select = controls.children[0].children[0];
  select.value = "1";
  select.change();
  assert.deepEqual(gap.data[0].cells.values[1],
                   ["85.300<br>(S1)", "90.000<br>(S1)", "100.123<br>(S1)"]);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    run_runtime(tmp_path, setup, body)
