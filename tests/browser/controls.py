"""Explicitly invoked checks of report controls with Chrome and the bundled Plotly.

Expected cells come from the JSON embedded in the written report. Displayed
cells come from the drawn page, so a wrong call into Plotly cannot pass.
"""

import csv
from pathlib import Path
import re

import pytest

from tests.real_data.report_metrics import parse_html

from .page import Page, wait_for

# Card kind: session, and two columns that sort differently from the initial order.
TABLES = {
    "racePace": ("race", 3, 4),
    "raceTirePaceTrend": ("race", 4, 5),
    "undercut": ("race", 4, 12),
    "practiceTirePaceTrend": ("practice", 0, 5),
    "qualifyingAttack": ("qualifying", 1, 8),
}
# One entry per drawn column, each holding its header and then its cells from top to bottom.
_READ_TABLE = """anchor => {
  const columns = new Map();
  for (const block of document.querySelectorAll(`[data-figure-anchor="${anchor}"] .column-block`)) {
    const key = block.parentNode;
    if (!columns.has(key)) columns.set(key, {x: key.getBoundingClientRect().x, cells: []});
    for (const cell of block.querySelectorAll(".column-cell")) {
      const text = cell.querySelector(".cell-text");
      columns.get(key).cells.push({header: block.id === "header", y: cell.getBoundingClientRect().y,
                                   text: text.textContent});
    }
  }
  return [...columns.values()].sort((a, b) => a.x - b.x).map(column =>
    column.cells.sort((a, b) => b.header - a.header || a.y - b.y).map(cell => cell.text));
}"""
_MENU_LABELS = """anchor => [...document.querySelectorAll(
  `[data-figure-anchor="${anchor}"] .updatemenu-header .updatemenu-item-text`)].map(text => text.textContent)"""


def _card(path: Path, kind: str) -> tuple[str, dict]:
    """Return a card's anchor and the figure exactly as embedded in the report."""
    wanted = "tirePaceTrend" if kind.endswith("TirePaceTrend") else kind
    match, = [(anchor, figure) for anchor, figure in parse_html(path.read_text(encoding="utf-8")).figures.items()
              if figure["layout"]["meta"]["f1ExplorerKind"] == wanted]
    return match


def _show(page: Page, anchor: str) -> None:
    """Scroll to the card, which is what makes the report draw it."""
    page.call("anchor => document.getElementById(anchor).scrollIntoView({behavior: 'instant'})", anchor)
    page.wait(f"Boolean(document.querySelector('[data-figure-anchor=\"{anchor}\"] .infolayer'))", f"{anchor} to be drawn")


def _choose(page: Page, anchor: str, menu: int, button: int) -> None:
    page.click("(anchor, menu) => document.querySelectorAll("
               "`[data-figure-anchor=\"${anchor}\"] .updatemenu-header`)[menu]", anchor, menu)
    page.click("(anchor, button) => document.querySelectorAll("
               "`[data-figure-anchor=\"${anchor}\"] .updatemenu-dropdown-button`)[button]", anchor, button)


def _sort_by(page: Page, anchor: str, column: int) -> None:
    """Choose a native select option; its popup is drawn outside the page."""
    page.call("""(anchor, column) => {
      const select = document.querySelector(`[id="${anchor}"] .table-controls select`);
      select.value = String(column);
      select.dispatchEvent(new Event("change", {bubbles: true}));
    }""", anchor, column)


def _control(page: Page, anchor: str, index: int) -> None:
    page.click("(anchor, index) => document.querySelectorAll(`[id=\"${anchor}\"] .table-controls button`)[index]",
               anchor, index)


def _plain(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


def _unwrapped(text: str) -> str:
    """Plotly breaks long cells at spaces, which then disappear from the drawn text."""
    return re.sub(r"\s+", "", _plain(text))


def _expect_table(page: Page, anchor: str, header: list[str], columns: list[list[str]],
                  label: str | None, context: str) -> None:
    """Wait for the drawn cells and the label shown on the closed menu."""
    expected = {"menu": [] if label is None else [label],
                "columns": [[*map(_unwrapped, (title, *cells))] for title, cells in zip(header, columns, strict=True)]}

    def read() -> dict:
        return {"menu": page.call(_MENU_LABELS, anchor),
                "columns": [[*map(_unwrapped, column)] for column in page.call(_READ_TABLE, anchor)]}

    wait_for(read, lambda shown: shown == expected, f"{context}: {expected}")


def _sorted(columns: list[list[str]], column: int, *, descending: bool = False) -> list[list[str]]:
    """Order rows as documented: numbers by value, other text by code point, missing last."""
    def number(text: str) -> float | None:
        try:
            return float(text)
        except ValueError:
            return None

    keys = columns[column]
    present = [row for row, text in enumerate(keys) if text not in {"—", "-", "", "削除"}]
    numeric = all(number(keys[row]) is not None for row in present)
    # Equal keys keep their original order in both directions, also with reverse=True.
    present.sort(key=lambda row: number(keys[row]) if numeric else keys[row].lower(), reverse=descending)
    order = present + [row for row in range(len(keys)) if row not in present]
    return [[cells[row] for row in order] for cells in columns]


@pytest.mark.parametrize("kind", TABLES)
def test_table_menu_sort_csv_and_restored_url(kind, open_page, reports, chrome):
    session, first, second = TABLES[kind]
    anchor, figure = _card(reports[session], kind)
    trace, = figure["data"]
    header = trace["header"]["values"]
    menus = figure["layout"].get("updatemenus", [])
    # P-32 has a single condition and therefore no menu.
    assert len(menus) == (kind != "practiceTirePaceTrend")
    labels = [button["label"] for menu in menus for button in menu["buttons"]] or [None]
    variants = [button["args"][0]["cells.values"][0] for menu in menus for button in menu["buttons"]] or [
        trace["cells"]["values"]]
    active = menus[0]["active"] if menus else 0
    last = len(variants) - 1
    assert not menus or any(columns != variants[0] for columns in variants), "the sample must change with the menu"
    page = open_page(session)

    def expect(columns: list[list[str]], index: int, context: str, shown: Page = page) -> None:
        _expect_table(shown, anchor, header, columns, labels[index], context)

    _show(page, anchor)
    expect(variants[active], active, "initial")
    if menus:
        # Every entry must be reachable and replace all cells while keeping the header.
        for index in (*range(len(variants)), 0):
            _choose(page, anchor, 0, index)
            expect(variants[index], index, "chosen")
            assert f"tab={anchor}:0:{index}" in page.evaluate("location.hash")

    _sort_by(page, anchor, first)
    expect(_sorted(variants[0], first), 0, "ascending")
    if menus:
        _choose(page, anchor, 0, last)
        expect(_sorted(variants[last], first), last, "ascending after a switch")
    _sort_by(page, anchor, second)
    _control(page, anchor, 0)
    expected = _sorted(variants[last], second, descending=True)
    assert expected != variants[last] != _sorted(variants[last], first), "the sample must show a reordering"
    expect(expected, last, "descending")

    _control(page, anchor, 1)
    download = chrome.downloads / f"{anchor}.csv"
    wait_for(download.is_file, bool, "the CSV download")
    with download.open(encoding="utf-8-sig", newline="") as file:
        rows = [row for row in csv.reader(file) if row]
    download.unlink()  # P-32 and R-20 use the same file name
    assert rows == [[*map(_plain, row)] for row in (header, *zip(*expected))]

    # A shared link shows the same view in a new tab, and its controls keep working.
    fragment = page.evaluate("location.hash")
    restored = open_page(session, fragment)
    _show(restored, anchor)
    expect(expected, last, f"restored from {fragment}", restored)
    if menus:
        _choose(restored, anchor, 0, 0)
        expect(_sorted(variants[0], second, descending=True), 0, "switch after restoring", restored)
    _sort_by(restored, anchor, -1)
    expect(variants[0], 0, "sort cleared after restoring", restored)

    # Editing the address of an open page applies the same state.
    restored.call("fragment => { location.hash = fragment; }", fragment)
    expect(expected, last, "address changed in an open page", restored)


def _expect_pair(page: Page, anchor: str, data: dict, first: int, second: int) -> None:
    """Compare the drawn pair: title, menus, traces, markers, and slider bounds."""
    payload = data["pairs"][f"{first},{second}"]
    labels = [button["label"] for button in data["buttons"]]
    expected = {
        "menus": [labels[data["driverNumbers"].index(number)] for number in (first, second)],
        "title": payload["layout"]["title.text"],
        "traces": [[trace["x"], trace["y"]] for trace in payload["traces"]],
        "markers": [sum(y is not None for y in trace["y"]) for trace in payload["traces"][1:]],
    }
    read = """anchor => {
      const node = document.querySelector(`[data-figure-anchor="${anchor}"]`);
      const shown = new Map([...node.querySelectorAll(".scatterlayer .trace")].map(
        group => [group.__data__[0].trace.index, group.querySelectorAll(".points path").length]));
      return {title: node.querySelector(".gtitle").textContent,
              traces: node.data.map(trace => [[...trace.x], [...trace.y]]),
              markers: node.data.slice(1).map((_, i) => shown.get(i + 1) || 0)};
    }"""
    wait_for(lambda: {"menus": page.call(_MENU_LABELS, anchor), **page.call(read, anchor)},
             lambda shown: shown == expected, f"pair {first},{second}: {expected}")
    low, high = payload["layout"]["yaxis.range"]
    sliders = """anchor => {
      const inputs = document.querySelectorAll(`[id="${anchor}"] .y-range-controls input`);
      return [inputs[0].min, inputs[0].value, inputs[1].value, inputs[1].max].map(Number);
    }"""
    wait_for(lambda: page.call(sliders, anchor),
             lambda bounds: bounds == pytest.approx([low, low, high, high]),
             f"sliders spanning exactly {low} to {high}")


def test_pair_gap_menus_swap_and_restored_url(open_page, reports):
    anchor, figure = _card(reports["race"], "pairGap")
    menus = figure["layout"]["updatemenus"]
    data = {**figure["layout"]["meta"]["pairGap"], "buttons": menus[0]["buttons"]}
    numbers = data["driverNumbers"]
    page = open_page("race")
    _show(page, anchor)
    pair = [data["initialA"], data["initialB"]]
    assert pair == numbers[:2]
    _expect_pair(page, anchor, data, *pair)

    _choose(page, anchor, 1, 2)
    _expect_pair(page, anchor, data, numbers[0], numbers[2])
    # Choosing the other car's driver moves that car to the first different driver.
    _choose(page, anchor, 0, 2)
    _expect_pair(page, anchor, data, numbers[2], numbers[0])
    _choose(page, anchor, 1, 1)
    _expect_pair(page, anchor, data, numbers[2], numbers[1])

    fragment = page.evaluate("location.hash")
    assert f"tab={anchor}:0:2" in fragment and f"tab={anchor}:1:1" in fragment
    restored = open_page("race", fragment)
    _show(restored, anchor)
    _expect_pair(restored, anchor, data, numbers[2], numbers[1])
    _choose(restored, anchor, 0, 0)
    _expect_pair(restored, anchor, data, numbers[0], numbers[1])
    restored.call("fragment => { location.hash = fragment; }", fragment)
    _expect_pair(restored, anchor, data, numbers[2], numbers[1])
