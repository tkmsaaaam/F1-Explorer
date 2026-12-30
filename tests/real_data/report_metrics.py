"""Values read back from written report HTML by the local regression suite."""

from collections import Counter
import hashlib
from html.parser import HTMLParser
import json
import re
from typing import Any

# Interactive tables whose displayed cells are compared, not only their presence.
TABLE_KINDS = {"racePace", "tirePaceTrend", "undercut", "qualifyingAttack"}
SAMPLE_ROWS = 12
PAIR_GAP_SAMPLE_LAPS = 10


class ReportParser(HTMLParser):
    """Collect card headings, embedded figures, plain tables, and headline metrics."""

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[str] = []
        self.headings: dict[str, str] = {}
        self.figures: dict[str, dict[str, Any]] = {}
        self.tables: list[list[list[str]]] = []
        self.terms: list[str] = []
        self.external: list[str] = []
        self._card = ""
        self._json = False
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        source = values.get("src") or (values.get("href") if tag == "link" else None) or ""
        if re.match(r"(https?:)?//", source):
            self.external.append(source)
        if tag == "article":
            self._card = values.get("id") or ""
        elif tag == "script":
            self._json = values.get("type") == "application/json"
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr":
            self.tables[-1].append([])
        elif tag in {"h2", "h3", "td", "th", "dt", "dd"}:
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "article":
            self._card = ""
        elif tag == "script":
            self._json = False
        elif tag in {"h2", "h3", "td", "th", "dt", "dd"} and self._text is not None:
            text = "".join(self._text)
            self._text = None
            if tag in {"td", "th"}:
                self.tables[-1][-1].append(text)
            elif tag in {"dt", "dd"}:
                self.terms.append(text)
            elif tag == "h2":
                self.sections.append(text)
            elif self._card:
                self.headings[self._card] = text

    def handle_data(self, data: str) -> None:
        if self._json:
            self.figures[self._card] = json.loads(data)
        elif self._text is not None:
            self._text.append(data)


def parse_html(html: str) -> ReportParser:
    parser = ReportParser()
    parser.feed(html)
    parser.close()
    return parser


def _element(html: str, opening: str, closing: str) -> str:
    start = html.index(opening)
    return html[start:html.index(closing, start)]


def _rows(columns: list[list[str]]) -> list[str]:
    return [" | ".join(row) for row in zip(*columns, strict=True)]


def _row_sample(rows: list[str]) -> dict[str, Any]:
    """Keep leading rows readable; the digest covers all of them."""
    return {"count": len(rows), "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
            "first": rows[:SAMPLE_ROWS]}


def _table_metrics(figure: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """Read the header and the rows shown by every menu entry of one card."""
    trace, = figure["data"]
    menus = figure["layout"].get("updatemenus", [])
    variants = {button["label"]: _rows(button["args"][0]["cells.values"][0])
                for menu in menus for button in menu["buttons"]}
    shown = _rows(trace["cells"]["values"])
    if menus:
        menu, = menus
        assert shown == variants[menu["buttons"][menu["active"]]["label"]], "initial cells differ from the active menu"
    reasons = Counter("+".join(item["reasons"]) if "reasons" in item else item["reason"]
                      for item in evidence["exclusions"])
    return {
        "header": " | ".join(trace["header"]["values"]),
        "variants": {label: _row_sample(rows) for label, rows in (variants or {"": shown}).items()},
        "exclusions": dict(sorted(reasons.items())),
    }


def _pair_sample(evidence: dict[str, Any], first: int, second: int) -> dict[str, Any]:
    """Sample the A−B gaps, events, and missing laps shown for one pair."""
    def gaps(a: int, b: int) -> dict[int, int | None]:
        trace = evidence["pairs"][f"{a},{b}"]["traces"][0]
        return {lap: None if gap is None else round(gap * 1000)
                for lap, gap in zip(trace["x"], trace["y"], strict=True)}

    own = gaps(first, second)
    assert gaps(second, first) == {lap: None if gap is None else -gap for lap, gap in own.items()}
    events = evidence["events"][f"{min(first, second)}-{max(first, second)}"]
    missing = evidence["pairs"][f"{first},{second}"]["traces"][-1]["customdata"]
    return {
        "gap_ms": {str(lap): gap for lap, gap in own.items() if lap % PAIR_GAP_SAMPLE_LAPS == 1},
        "missing": dict(sorted(Counter(reason for reason, in missing).items())),
        "events": [f"{item['lap']} {item['kind']} {item['driver']} {item['detail']}" for item in events],
    }


def _pair_gap_metrics(evidence: dict[str, Any]) -> dict[str, Any]:
    """Sample the initial pair and the first and last cars; totals cover every pair."""
    numbers = evidence["driverNumbers"]
    return {
        "pairs": len(evidence["pairs"]),
        "status_spans": [f"{item['start']}-{item['end']} {item['kind']}" for item in evidence["statusSpans"]],
        "events_by_kind": dict(sorted(Counter(
            item["kind"] for items in evidence["events"].values() for item in items).items())),
        "samples": {f"{first},{second}": _pair_sample(evidence, first, second) for first, second in (
            (evidence["initialA"], evidence["initialB"]), (numbers[0], numbers[-1]))},
    }


def report_metrics(html: str) -> dict[str, Any]:
    """Sample a session report exactly as it was written to disk."""
    parser = parse_html(html)
    assert not parser.external, f"report loads external resources: {parser.external}"
    assert parser.headings.keys() == parser.figures.keys(), "a card lost its figure or heading"
    terms = parse_html(_element(html, '<aside class="metrics" id="key-metrics"', "</aside>")).terms
    metrics: dict[str, Any] = {
        "key_metrics": [f"{term}: {value}" for term, value in zip(terms[::2], terms[1::2], strict=True)],
        "cards": [f"{heading} ({len(parser.figures[card]['data'])})" for card, heading in parser.headings.items()],
        "tables": {},
    }
    for card, figure in parser.figures.items():
        meta = figure["layout"].get("meta") or {}
        kind = meta.get("f1ExplorerKind")
        if kind in TABLE_KINDS:
            metrics["tables"][kind] = _table_metrics(figure, meta[kind])
            if kind == "qualifyingAttack":
                metrics["cutlines"] = meta[kind]["cutlines"]
        elif kind == "pairGap":
            metrics["pair_gap"] = _pair_gap_metrics(meta[kind])
    return metrics


def season_metrics(html: str) -> dict[str, Any]:
    """Sample the season page and every row of its teammate section."""
    parser = parse_html(html)
    assert not parser.external, f"report loads external resources: {parser.external}"
    section = parse_html(_element(html, "<section id='season-teammates'>", "</section>"))
    return {"sections": parser.sections,
            "teammates": [[" | ".join(row) for row in table] for table in section.tables]}
