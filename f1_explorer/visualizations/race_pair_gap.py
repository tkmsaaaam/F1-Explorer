"""Any-two-car same-lap crossing gaps with overlaid race events (R-19).

The gap is always ``A - B`` in seconds: positive means A crossed that lap's
timing line later than B, negative means A crossed earlier.  This is the same
same-lap crossing basis as R-03..06, not the on-track distance or the official
live gap.  Missing timestamps are retained as reasons instead of zero.

Python owns all gap, reason, event, and axis calculations and publishes a
ready-to-apply payload for every ordered pair in ``layout.meta.pairGap.pairs``;
the browser runtime only applies the selected payload and tracks menu state.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import pandas
import plotly.graph_objects as go
from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.scalars import positive_integer
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.output import WarningLoggerLike, resolve_output_dir, save_plotly
from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.pair_gap_spec import (
    EVENT_KINDS, EVENT_STYLES, STATUS_PRIORITY, STATUS_STYLES, pair_key,
)
from f1_explorer.visualizations.race_metrics import (
    has_timed_drivers,
    has_timed_pair,
    pair_gap_observations,
    status_reasons,
)
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key

tracer = trace.get_tracer(__name__)

_STATUS_PRIORITY = STATUS_PRIORITY
_PENALTY_RE = re.compile(r"TIME PENALTY|DRIVE[- ]THROUGH|STOP[- ]AND[- ]GO", re.I)
_CAR_RE = re.compile(r"\bCAR\s+(\d+)", re.I)
_MISSING_MARKER_STYLE = ("欠測（理由はホバー）", "x", "#6b7280", 7)


@dataclass(frozen=True, slots=True)
class PairEvent:
    """One event overlaid on the A−B gap series; ``driver_number`` is None for both cars."""

    lap_number: int
    kind: str
    driver_number: int | None
    detail: str


@dataclass(frozen=True, slots=True)
class StatusSpan:
    """A contiguous range of laps under a session-wide flag."""

    kind: str
    start_lap: int
    end_lap: int


def _timedelta(value: object) -> timedelta | None:
    if value is None:
        return None
    if not isinstance(value, timedelta):
        try:
            if pandas.isna(value):
                return None
        except (TypeError, ValueError):
            return None
        if isinstance(value, (int, float)):
            seconds = float(value)
            return timedelta(seconds=seconds) if isfinite(seconds) else None
        return None
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    try:
        if pandas.isna(value):
            return None
    except (TypeError, ValueError):
        return None
    text = str(value).strip()
    return text or None


def _driver_rows(laps: pandas.DataFrame) -> dict[int, list[tuple[int, pandas.Series]]]:
    """Index lap rows by driver number and valid lap number, in lap order."""
    if laps is None or not isinstance(laps, pandas.DataFrame):
        return {}
    required = {"DriverNumber", "LapNumber"}
    if not required.issubset(laps.columns):
        return {}
    grouped: dict[int, list[tuple[int, pandas.Series]]] = defaultdict(list)
    for _, row in laps.iterrows():
        number = positive_integer(row.get("DriverNumber"))
        lap_number = positive_integer(row.get("LapNumber"))
        if number is None or lap_number is None:
            continue
        grouped[number].append((lap_number, row))
    for rows in grouped.values():
        rows.sort(key=lambda item: item[0])
    return dict(grouped)


def _driver_events(number: int, rows: Sequence[tuple[int, pandas.Series]]) -> list[PairEvent]:
    """Pit, tyre change, and penalty events belonging to one car."""
    events: list[PairEvent] = []
    previous: tuple[int, pandas.Series] | None = None
    for lap_number, row in rows:
        pit_in = _timedelta(row.get("PitInTime")) is not None
        pit_out = _timedelta(row.get("PitOutTime")) is not None
        if pit_in or pit_out:
            detail = "＋".join(part for part, flag in (("ピットイン", pit_in), ("ピットアウト", pit_out)) if flag)
            events.append(PairEvent(lap_number, "pit", number, detail))

        compound = _optional_text(row.get("Compound"))
        raw_stint = row.get("Stint")
        stint = positive_integer(raw_stint)
        if previous is not None and previous[0] == lap_number - 1:
            previous_compound = _optional_text(previous[1].get("Compound"))
            previous_stint = positive_integer(previous[1].get("Stint"))
            changes: list[str] = []
            if compound and previous_compound and compound.upper() != previous_compound.upper():
                changes.append(f"{previous_compound.upper()}→{compound.upper()}")
            if stint is not None and previous_stint is not None and stint != previous_stint:
                changes.append(f"Stint {previous_stint}→{stint}")
            if changes:
                events.append(PairEvent(lap_number, "tyre_change", number, " / ".join(changes)))
        previous = (lap_number, row)
    return events


def _message_time(value: object, origin: datetime | None) -> timedelta | None:
    """Read a race-control timestamp as seconds since the session origin.

    FastF1 3.10 stores ``race_control_messages.Time`` as a UTC wall-clock
    timestamp while lap and track-status times are session-elapsed timedeltas.
    Without the session's UTC origin the message cannot be placed on a lap.
    """
    elapsed = _timedelta(value)
    if elapsed is not None:
        return elapsed
    if origin is None or not isinstance(value, datetime):
        return None
    stamp = value
    base = origin
    if stamp.tzinfo is not None and base.tzinfo is None:
        stamp = stamp.replace(tzinfo=None)
    elif stamp.tzinfo is None and base.tzinfo is not None:
        base = base.replace(tzinfo=None)
    delta = stamp - base
    return delta if isinstance(delta, timedelta) else None


def _penalty_events(
    messages: pandas.DataFrame | None,
    numbers: set[int],
    timeline: Sequence[tuple[timedelta, int]],
    origin: datetime | None = None,
) -> list[PairEvent]:
    """Map steward penalty messages to the first lap reached by the penalized car.

    ``timeline`` holds sorted ``(crossing_time, driver_number, lap_number)``
    points.  Only crossings of the car named in the message are used, so
    another car's lap cannot select the message's lap.  Later race-control
    entries after the last crossing are ignored rather than assigned to a
    fabricated lap.
    """
    if messages is None or not isinstance(messages, pandas.DataFrame) or messages.empty:
        return []
    if not {"Message"}.issubset(messages.columns) or not timeline:
        return []
    events: list[PairEvent] = []
    for _, row in messages.iterrows():
        text = _optional_text(row.get("Message"))
        if not text or "NO PENALTY" in text.upper() or not _PENALTY_RE.search(text):
            continue
        when = _message_time(row.get("Time"), origin)
        if when is None:
            continue
        cars: set[int] = set()
        scope = positive_integer(row.get("RacingNumber"))
        if scope is not None:
            cars.add(scope)
        cars.update(int(text_number) for text_number in _CAR_RE.findall(text))
        cars &= numbers
        if not cars:
            continue
        lap_number = next((lap for at, number, lap in timeline if number in cars and at >= when), None)
        if lap_number is None:
            continue
        kind = "penalty_served" if "PENALTY SERVED" in text.upper() else "penalty"
        for number in sorted(cars):
            events.append(PairEvent(lap_number, kind, number, text))
    return events


def position_reversals(driver_a: DriverLaps, driver_b: DriverLaps) -> list[PairEvent]:
    """Find laps where the two cars' running positions swap order.

    Only consecutive laps with valid positions for both cars are compared; a
    missing position breaks the comparison instead of being treated as a rank.
    """
    max_lap = max(max(driver_a.laps, default=0), max(driver_b.laps, default=0))
    events: list[PairEvent] = []
    previous: tuple[int, int] | None = None
    for number in range(1, max_lap + 1):
        own = driver_a.laps.get(number)
        other = driver_b.laps.get(number)
        pos_a = own.position if own is not None else None
        pos_b = other.position if other is not None else None
        if pos_a is None or pos_b is None or pos_a == pos_b:
            previous = None
            continue
        current = (pos_a, pos_b)
        if previous is not None and (previous[0] - previous[1]) * (pos_a - pos_b) < 0:
            label_a = driver_a.driver.name or str(driver_a.driver.number)
            label_b = driver_b.driver.name or str(driver_b.driver.number)
            before = label_a if previous[0] < previous[1] else label_b
            after = label_a if pos_a < pos_b else label_b
            events.append(PairEvent(number, "position_reversal", None, f"{before}先行→{after}先行"))
        previous = current
    return events


def _event_sort_key(event: PairEvent) -> tuple[int, str, int, str]:
    return (event.lap_number, event.kind, event.driver_number or 0, event.detail)


def _compose_pair_events(
    driver_a: DriverLaps,
    driver_b: DriverLaps,
    per_driver_events: Mapping[int, Sequence[PairEvent]],
    penalties: Sequence[PairEvent],
) -> list[PairEvent]:
    """Combine cached pit/tyre events, reversals, and penalties for one pair."""
    a_number, b_number = driver_a.driver.number, driver_b.driver.number
    included = {a_number, b_number}
    return sorted(
        list(per_driver_events.get(a_number, ()))
        + list(per_driver_events.get(b_number, ()))
        + position_reversals(driver_a, driver_b)
        + [event for event in penalties if event.driver_number in included],
        key=_event_sort_key,
    )


def pair_events(
    driver_a: DriverLaps,
    driver_b: DriverLaps,
    laps: pandas.DataFrame,
    messages: pandas.DataFrame | None = None,
    *,
    origin: datetime | None = None,
) -> list[PairEvent]:
    """All overlaid events for one ordered pair, sorted by lap then kind."""
    rows = _driver_rows(laps)
    a_number, b_number = driver_a.driver.number, driver_b.driver.number
    per_driver_events = {
        number: _driver_events(number, rows.get(number, []))
        for number in {a_number, b_number}
    }
    timeline = _crossing_timeline((driver_a, driver_b))
    penalties = _penalty_events(messages, {a_number, b_number}, timeline, origin)
    return _compose_pair_events(driver_a, driver_b, per_driver_events, penalties)


def _crossing_timeline(drivers: Sequence[DriverLaps]) -> list[tuple[timedelta, int, int]]:
    """Sorted ``(crossing_time, driver_number, lap_number)`` points."""
    return sorted(
        (lap.at, dl.driver.number, number)
        for dl in drivers
        for number, lap in dl.laps.items()
        if lap.at is not None
    )


def status_spans(laps: pandas.DataFrame, track_status: pandas.DataFrame | None) -> tuple[StatusSpan, ...]:
    """Map session-wide SC / VSC / red-flag intervals onto real lap numbers."""
    if track_status is None or not isinstance(track_status, pandas.DataFrame) or track_status.empty:
        return ()
    if not {"Time", "Status"}.issubset(track_status.columns):
        return ()
    rows = _driver_rows(laps)
    starts: dict[int, list[timedelta]] = defaultdict(list)
    ends: dict[int, list[timedelta]] = defaultdict(list)
    for driver_rows in rows.values():
        for number, row in driver_rows:
            at = _timedelta(row.get("Time"))
            start = _timedelta(row.get("LapStartTime"))
            if start is None and at is not None:
                lap_time = _timedelta(row.get("LapTime"))
                start = at - lap_time if lap_time is not None else None
            if start is not None:
                starts[number].append(start)
            if at is not None:
                ends[number].append(at)
    boundaries: dict[int, tuple[timedelta, timedelta]] = {}
    for number in sorted(set(starts) | set(ends)):
        low = min(starts[number]) if starts[number] else None
        high = max(ends[number]) if ends[number] else None
        if low is None or high is None or high < low:
            continue
        boundaries[number] = (low, high)
    if not boundaries:
        return ()

    ordered_laps = sorted(boundaries)
    fallback = max((end - start for start, end in boundaries.values()), default=timedelta(seconds=90))
    intervals: dict[int, tuple[timedelta, timedelta]] = {}
    for index, number in enumerate(ordered_laps):
        start, end = boundaries[number]
        if index > 0:
            start = min(start, boundaries[ordered_laps[index - 1]][1])
        else:
            start = min(start, end - fallback)
        if index + 1 < len(ordered_laps):
            end = max(end, boundaries[ordered_laps[index + 1]][0])
        else:
            end = max(end, start + fallback)
        intervals[number] = (start, end)

    status_rows = sorted(
        ((when, str(row.get("Status")).strip())
         for _, row in track_status.iterrows()
         if (when := _timedelta(row.get("Time"))) is not None),
        key=lambda item: item[0],
    )
    flagged: dict[int, set[str]] = defaultdict(set)
    last_end = max(end for _, end in intervals.values())
    for index, (when, status) in enumerate(status_rows):
        kinds = [reason for reason in status_reasons(status) if reason in _STATUS_PRIORITY]
        if not kinds:
            continue
        kind = min(kinds, key=_STATUS_PRIORITY.get)
        until = status_rows[index + 1][0] if index + 1 < len(status_rows) else last_end + timedelta(days=1)
        for number, (start, end) in intervals.items():
            if start <= until and when <= end:
                flagged[number].add(kind)

    spans: list[StatusSpan] = []
    active: dict[str, list[int]] = defaultdict(list)
    for number in ordered_laps:
        kinds = flagged.get(number, set())
        for kind in sorted(kinds, key=lambda item: _STATUS_PRIORITY[item]):
            active[kind].append(number)
        for kind in list(active):
            if kind not in kinds and active[kind]:
                spans.append(StatusSpan(kind, active[kind][0], active[kind][-1]))
                del active[kind]
    for kind, numbers in active.items():
        if numbers:
            spans.append(StatusSpan(kind, numbers[0], numbers[-1]))
    return tuple(sorted(spans, key=lambda item: (item.start_lap, _STATUS_PRIORITY[item.kind], item.end_lap)))


def _event_payload(
    events: Sequence[PairEvent],
    y_by_lap: Mapping[int, float],
    driver_labels: Mapping[int, str],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in EVENT_KINDS}
    for event in events:
        if event.kind not in grouped:
            continue
        value = y_by_lap.get(event.lap_number)
        grouped[event.kind].append({
            "x": event.lap_number,
            "y": value if value is not None and isfinite(value) else 0.0,
            "customdata": [event.detail, driver_labels.get(event.driver_number, "両車")],
        })
    return grouped


def _pair_payload(
    driver_a: DriverLaps,
    driver_b: DriverLaps,
    events: Sequence[PairEvent],
    driver_labels: Mapping[int, str],
    driver_numbers: Sequence[int],
) -> dict[str, Any]:
    """Ready-to-apply trace and layout updates for one ordered pair."""
    observations = pair_gap_observations(driver_a, driver_b)
    x = [item.lap_number for item in observations]
    y = [item.seconds for item in observations]
    reasons = [item.reason for item in observations]
    label_a = driver_labels[driver_a.driver.number]
    label_b = driver_labels[driver_b.driver.number]
    event_payload = _event_payload(events, {lap: value for lap, value in zip(x, y) if value is not None}, driver_labels)
    missing_x = [item.lap_number for item in observations if item.seconds is None]
    missing_reasons = [item.reason or "" for item in observations if item.seconds is None]

    traces: list[dict[str, Any]] = [{
        "x": x, "y": y, "name": f"{label_a} − {label_b}",
        "customdata": [[reason or ""] for reason in reasons],
    }]
    for kind in EVENT_KINDS:
        payload = event_payload[kind]
        traces.append({
            "x": [item["x"] for item in payload],
            "y": [item["y"] for item in payload],
            "customdata": [item["customdata"] for item in payload],
        })
    traces.append({
        "x": missing_x, "y": [0.0] * len(missing_x),
        "customdata": [[reason] for reason in missing_reasons],
    })

    # Keep y=0 in range so missing and zero-y event markers stay hoverable.
    bounds = [value for value in y if value is not None and isfinite(value)]
    bounds.append(0.0)
    layout: dict[str, Any] = {
        "title.text": f"任意の2台間の同ラップ通過差（A−B）: {label_a} − {label_b}",
        "updatemenus[0].active": driver_numbers.index(driver_a.driver.number),
        "updatemenus[1].active": driver_numbers.index(driver_b.driver.number),
    }
    if len(bounds) >= 2:
        low, high = min(bounds), max(bounds)
        padding = (high - low or max(abs(high), 1)) * 0.02
        layout["yaxis.autorange"] = False
        layout["yaxis.range"] = [low - padding, high + padding]
    else:
        layout["yaxis.autorange"] = True
    return {"traces": traces, "layout": layout}


def _build_pair_meta(
    ordered: Sequence[DriverLaps],
    laps: pandas.DataFrame,
    messages: pandas.DataFrame | None,
    spans: Sequence[StatusSpan],
    origin: datetime | None,
) -> dict[str, Any]:
    driver_numbers = [dl.driver.number for dl in ordered]
    driver_labels = {
        dl.driver.number: (
            f"{dl.driver.name} ({dl.driver.number})" if dl.driver.name else str(dl.driver.number)
        )
        for dl in ordered
    }
    max_lap = max((max(dl.laps) for dl in ordered if dl.laps), default=0)
    lap_numbers = list(range(1, max_lap + 1))

    rows = _driver_rows(laps)
    per_driver_events = {
        dl.driver.number: _driver_events(dl.driver.number, rows.get(dl.driver.number, []))
        for dl in ordered
    }
    penalty_messages = messages if isinstance(messages, pandas.DataFrame) else None
    penalties = _penalty_events(
        penalty_messages, set(driver_numbers), _crossing_timeline(ordered), origin,
    ) if penalty_messages is not None and not penalty_messages.empty else []
    events_by_pair = {
        pair_key(a.driver.number, b.driver.number): _compose_pair_events(a, b, per_driver_events, penalties)
        for i, a in enumerate(ordered)
        for b in ordered[i + 1:]
    }
    pairs = {
        f"{a.driver.number},{b.driver.number}": _pair_payload(
            a, b, events_by_pair[pair_key(a.driver.number, b.driver.number)],
            driver_labels, driver_numbers,
        )
        for a in ordered for b in ordered if a.driver.number != b.driver.number
    }
    return {
        "f1ExplorerKind": "pairGap",
        "pairGap": {
            "driverNumbers": driver_numbers,
            "driverLabels": [driver_labels[number] for number in driver_numbers],
            "laps": lap_numbers,
            "events": {
                key: [
                    {"lap": item.lap_number, "kind": item.kind,
                     "driver": item.driver_number, "detail": item.detail}
                    for item in items
                ]
                for key, items in events_by_pair.items()
            },
            "pairs": pairs,
            "initialA": driver_numbers[0],
            "initialB": driver_numbers[1],
            "statusSpans": [
                {"kind": span.kind, "start": span.start_lap, "end": span.end_lap}
                for span in spans
            ],
        },
    }


def _status_shapes(spans: Sequence[StatusSpan]) -> list[dict[str, Any]]:
    shapes: list[dict[str, Any]] = []
    for span in spans:
        _, color = STATUS_STYLES[span.kind]
        shapes.append({
            "type": "rect",
            "xref": "x", "yref": "paper",
            "x0": span.start_lap - 0.5, "x1": span.end_lap + 0.5,
            "y0": 0, "y1": 1,
            "fillcolor": color, "line": {"width": 0}, "layer": "below",
        })
    return shapes


def build_pair_gap_figure(
    ordered: Sequence[DriverLaps],
    laps: pandas.DataFrame,
    messages: pandas.DataFrame | None = None,
    track_status: pandas.DataFrame | None = None,
    *,
    origin: datetime | None = None,
) -> go.Figure | None:
    """Build the interactive A−B gap figure with driver menus and event overlays."""
    if len(ordered) < 2 or not has_timed_drivers(ordered):
        return None
    spans = status_spans(laps, track_status)
    meta = _build_pair_meta(ordered, laps, messages, spans, origin)
    data = meta["pairGap"]
    driver_numbers = data["driverNumbers"]
    initial = data["pairs"][f"{data['initialA']},{data['initialB']}"]
    traces = initial["traces"]

    figure_traces: list[go.Scatter] = [go.Scatter(
        x=traces[0]["x"], y=traces[0]["y"], mode="lines", name=traces[0]["name"],
        connectgaps=False, line={"width": 2},
        customdata=traces[0]["customdata"],
        hovertemplate="実ラップ %{x}<br>A−B: %{y:+.3f} s（正=Aが後方）<br>欠測: %{customdata[0]}<extra></extra>",
    )]
    for index, kind in enumerate(EVENT_KINDS, start=1):
        label, symbol, color = EVENT_STYLES[kind]
        figure_traces.append(go.Scatter(
            x=traces[index]["x"], y=traces[index]["y"], mode="markers", name=label,
            marker={"symbol": symbol, "color": color, "size": 10,
                    "line": {"color": "#ffffff", "width": 1}},
            customdata=traces[index]["customdata"],
            hovertemplate=f"実ラップ %{{x}}<br>{label}<br>%{{customdata[0]}}<br>車両: %{{customdata[1]}}<extra></extra>",
        ))
    name, symbol, color, size = _MISSING_MARKER_STYLE
    figure_traces.append(go.Scatter(
        x=traces[-1]["x"], y=traces[-1]["y"], mode="markers", name=name,
        marker={"symbol": symbol, "color": color, "size": size},
        customdata=traces[-1]["customdata"],
        hovertemplate="実ラップ %{x}<br>欠測理由: %{customdata[0]}<extra></extra>",
    ))

    def driver_menu(menu_index: int, x: float, active: int) -> dict[str, Any]:
        return {
            "buttons": [
                {"label": label, "method": "update", "execute": False,
                 "args": [{"menu": menu_index, "driver": number}]}
                for number, label in zip(driver_numbers, data["driverLabels"])
            ],
            "type": "dropdown", "direction": "down",
            "x": x, "y": 1.10, "xanchor": "left", "active": active,
        }

    yaxis = {"title": "A−B [s]（正: Aが後方 / 負: Aが先行）",
             "gridcolor": "#d9d9d9", "zerolinecolor": "#666666"}
    if "yaxis.range" in initial["layout"]:
        yaxis["autorange"] = False
        yaxis["range"] = initial["layout"]["yaxis.range"]
    figure = go.Figure(data=figure_traces)
    figure.update_layout(
        title={"text": initial["layout"]["title.text"], "y": 0.97, "yanchor": "top"},
        xaxis={"title": "実ラップ番号 [lap]", "gridcolor": "#d9d9d9"},
        yaxis=yaxis,
        hovermode="closest",
        legend={"orientation": "h", "x": 1, "xanchor": "right", "y": 0.98, "yanchor": "top",
                "bgcolor": "rgba(255,255,255,0.85)"},
        margin={"l": 70, "r": 30, "t": 150, "b": 140},
        height=900,
        updatemenus=[driver_menu(0, 0, 0), driver_menu(1, 0.38, 1)],
        shapes=_status_shapes(spans),
        meta=meta,
    )
    return figure


@tracer.start_as_current_span("race_pair_gap")
def execute(session: Session, log: WarningLoggerLike, output_dir: str | Path) -> None:
    """Build the R-19 pair-gap card, or skip when fewer than two timed drivers exist."""
    ranks = driver_order(session)
    ordered_laps = sorted(
        make_driver_laps_set(session.laps),
        key=lambda item: driver_sort_key(item.driver.number, ranks),
    )
    if not has_timed_pair(session.laps):
        log.info("Skipping pair gap: fewer than two drivers with crossing times")
        return
    messages = getattr(session, "race_control_messages", None)
    track_status = getattr(session, "track_status", None)
    origin = getattr(session, "t0_date", None)
    figure = build_pair_gap_figure(ordered_laps, session.laps, messages, track_status, origin=origin)
    if figure is None:
        return
    output_path = resolve_output_dir(session, output_dir) / "pair_gap.png"
    save_plotly(figure, output_path, log, width=1920, height=1080)


__all__ = [
    "EVENT_KINDS",
    "EVENT_STYLES",
    "PairEvent",
    "STATUS_STYLES",
    "StatusSpan",
    "build_pair_gap_figure",
    "execute",
    "pair_events",
    "pair_key",
    "position_reversals",
    "status_spans",
]
