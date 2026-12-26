"""Undercut / overcut verification from two cars' pit windows and same-lap gaps (R-21).

A candidate is an ordered pair of pit stops ``(A, B)`` where A enters the pit
lane first and B follows within ``max_window_laps``.  The measurement runs from
the last lap before A's in-lap to B's out-lap, using the same same-lap crossing
difference ``A−B`` as R-03–06 and R-19.  Each car's elapsed time across that
window is split into disjoint segments — old-tyre laps, in-lap drive, pit-lane
transit, out-lap drive, and new-tyre laps — so every lap and pit transit is
counted exactly once and the phase differences add up to the net gap change.

Positive phase or net values mean A spent more time than B (A lost ground);
negative values mean A gained.  Pit-lane transit is the R-09 entry-to-exit
time, not net pit loss or stationary work time.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from math import isfinite
from typing import Any, Mapping, Sequence

import pandas
import plotly.graph_objects as go

from f1_explorer.scalars import positive_integer
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.race_metrics import (
    pair_gap_observations, status_reasons,
)

MAX_WINDOW_LAPS = 6
WINDOW_VARIANTS = (2, 4, 6)
TRAFFIC_THRESHOLD = 1.0
PHASES = ("in_lap", "pit_lane", "out_lap", "old_tyre", "new_tyre")
_FLAG_REASONS = frozenset({"safety_car", "virtual_safety_car", "red_flag", "yellow_flag"})
_MISSING = "—"
_HEADER = (
    "車両A（先に停止）", "車両B（後に停止）", "A 停止周 / 交換", "B 停止周 / 交換",
    "停止間隔 [lap]", "交換前 A−B [s]", "インラップ差 [s]", "ピットレーン差 [s]",
    "アウトラップ差 [s]", "旧タイヤ差 [s]", "新タイヤ差 [s]",
    "交換後 A−B [s]", "相対変化 [s]", "判定", "SC／渋滞の注記",
)


def _timedelta(value: object) -> timedelta | None:
    if value is None:
        return None
    if isinstance(value, timedelta):
        return value
    try:
        if pandas.isna(value):
            return None
    except (TypeError, ValueError):
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        return timedelta(seconds=seconds) if isfinite(seconds) else None
    return None


def _text(value: object) -> str:
    if value is None:
        return "不明"
    try:
        if pandas.isna(value):
            return "不明"
    except (TypeError, ValueError):
        return "不明"
    text = str(value).strip().upper()
    return text or "不明"


def _seconds(value: float | None) -> str:
    if value is None or not isfinite(value):
        return _MISSING
    return f"{value:+.3f}"


def _gap(delta: timedelta | None) -> float | None:
    if delta is None:
        return None
    seconds = delta.total_seconds()
    return seconds if isfinite(seconds) else None


@dataclass(frozen=True, slots=True)
class PitStop:
    """One matched pit stop using R-09's in-lap/out-lap timing condition."""

    driver_number: int
    driver_name: str
    in_lap: int
    out_lap: int
    pit_in: timedelta
    pit_out: timedelta
    pit_lane: float
    old_compound: str
    new_compound: str

    @property
    def label(self) -> str:
        return f"{self.in_lap}（{self.old_compound}→{self.new_compound}）"


@dataclass(frozen=True, slots=True)
class UndercutCandidate:
    """One complete A-first pit window with non-overlapping phase differences."""

    driver_a: int
    driver_b: int
    name_a: str
    name_b: str
    stop_a: PitStop
    stop_b: PitStop
    base_gap: float
    post_gap: float
    net_change: float
    phase_deltas: Mapping[str, float]
    verdict: str
    note: str
    flag_laps: tuple[tuple[int, str, int], ...]
    traffic_laps: tuple[tuple[int, int], ...]

    @property
    def stop_gap(self) -> int:
        return self.stop_b.in_lap - self.stop_a.in_lap


@dataclass(frozen=True, slots=True)
class UndercutExclusion:
    """A candidate pit window whose gap or segment timing could not be measured."""

    driver_a: int
    driver_b: int
    name_a: str
    name_b: str
    a_in_lap: int
    b_in_lap: int
    reason: str


@dataclass(frozen=True, slots=True)
class UndercutVariant:
    """One stop-gap filter of the undercut table."""

    label: str
    max_stop_gap: int
    candidates: tuple[UndercutCandidate, ...]


@dataclass(frozen=True, slots=True)
class UndercutAnalysis:
    """All variants and evidence backing the interactive R-21 card."""

    variants: tuple[UndercutVariant, ...]
    exclusions: tuple[UndercutExclusion, ...]
    max_window_laps: int = MAX_WINDOW_LAPS
    traffic_threshold: float = TRAFFIC_THRESHOLD


def _row_index(laps: pandas.DataFrame) -> dict[int, dict[int, pandas.Series]]:
    """Index lap rows by driver number and valid lap number."""
    if not isinstance(laps, pandas.DataFrame):
        return {}
    if not {"DriverNumber", "LapNumber"}.issubset(laps.columns):
        return {}
    grouped: dict[int, dict[int, pandas.Series]] = {}
    for _, row in laps.iterrows():
        number = positive_integer(row.get("DriverNumber"))
        lap_number = positive_integer(row.get("LapNumber"))
        if number is None or lap_number is None:
            continue
        grouped.setdefault(number, {})[lap_number] = row
    return grouped


def extract_pit_stops(laps: pandas.DataFrame, ranks: Mapping[str, int] | None = None) -> list[PitStop]:
    """Match pit-in and pit-out rows with R-09's consecutive-lap criterion."""
    indexed = _row_index(laps)
    stops: list[PitStop] = []
    for number in sorted(indexed, key=lambda item: (ranks or {}).get(str(item), 10**6)):
        rows = indexed[number]
        for in_lap in sorted(rows):
            out_lap = in_lap + 1
            in_row, out_row = rows[in_lap], rows.get(out_lap)
            if out_row is None:
                continue
            pit_in = _timedelta(in_row.get("PitInTime"))
            lap_start = _timedelta(out_row.get("LapStartTime"))
            pit_out = _timedelta(out_row.get("PitOutTime"))
            if pit_in is None or lap_start is None or pit_out is None:
                continue
            if not pit_in <= lap_start <= pit_out:
                continue
            raw_driver = in_row.get("Driver")
            name = "" if raw_driver is None or pandas.isna(raw_driver) else str(raw_driver)
            pit_lane = _gap(pit_out - pit_in)
            if pit_lane is None:
                continue
            stops.append(PitStop(
                driver_number=number,
                driver_name=name,
                in_lap=in_lap,
                out_lap=out_lap,
                pit_in=pit_in,
                pit_out=pit_out,
                pit_lane=pit_lane,
                old_compound=_text(in_row.get("Compound")),
                new_compound=_text(out_row.get("Compound")),
            ))
    return stops


def _crossings(rows: Mapping[int, pandas.Series], start_lap: int, end_lap: int) -> dict[int, timedelta] | None:
    result: dict[int, timedelta] = {}
    for lap_number in range(start_lap, end_lap + 1):
        at = _timedelta(rows.get(lap_number, {}).get("Time") if lap_number in rows else None)
        if at is None:
            return None
        result[lap_number] = at
    return result


def _segment_durations(
        crossings: Mapping[int, timedelta],
        start_lap: int,
        end_lap: int,
        stops: Sequence[PitStop],
) -> dict[str, float] | None:
    """Partition one car's window into disjoint phase durations [s].

    For each pit stop, the two-lap interval ``[in_lap - 1, out_lap]`` is split
    into in-lap drive, pit-lane transit, and out-lap drive; the out-lap is
    skipped in the loop so no elapsed time is counted twice.
    """
    by_in_lap = {stop.in_lap: stop for stop in stops}
    totals = dict.fromkeys(PHASES, 0.0)
    pitted_before = False
    lap = start_lap + 1
    while lap <= end_lap:
        start = crossings.get(lap - 1)
        end = crossings.get(lap)
        if start is None or end is None or end < start:
            return None
        stop = by_in_lap.get(lap)
        if stop is not None and stop.out_lap <= end_lap:
            after = crossings.get(stop.out_lap)
            if after is None or after < stop.pit_out or stop.pit_in < start:
                return None
            in_drive = _gap(stop.pit_in - start)
            out_drive = _gap(after - stop.pit_out)
            if None in (in_drive, out_drive):
                return None
            pit_lane = stop.pit_lane
            totals["in_lap"] += in_drive
            totals["pit_lane"] += pit_lane
            totals["out_lap"] += out_drive
            pitted_before = True
            lap = stop.out_lap + 1
            continue
        duration = _gap(end - start)
        if duration is None:
            return None
        totals["new_tyre" if pitted_before else "old_tyre"] += duration
        lap += 1
    total = _gap(crossings[end_lap] - crossings[start_lap])
    if total is None or abs(sum(totals.values()) - total) > 1e-6:
        return None
    return totals


def _annotations(
        rows_a: Mapping[int, pandas.Series],
        rows_b: Mapping[int, pandas.Series],
        start_lap: int,
        end_lap: int,
        traffic: Mapping[int, Mapping[int, float]],
) -> tuple[tuple[tuple[int, str, int], ...], tuple[tuple[int, int], ...], str]:
    flag_laps: dict[int, tuple[set[str], set[int]]] = {}
    traffic_laps: dict[int, set[int]] = {}
    flags_by_car = (
        {lap: set(status_reasons(row.get("TrackStatus"))) & _FLAG_REASONS
         for lap, row in rows_a.items()},
        {lap: set(status_reasons(row.get("TrackStatus"))) & _FLAG_REASONS
         for lap, row in rows_b.items()},
    )
    for lap_number in range(start_lap + 1, end_lap + 1):
        flags: set[str] = set()
        cars: set[int] = set()
        for number, by_lap in enumerate(flags_by_car, start=1):
            if lap_number in traffic.get(number, {}):
                traffic_laps.setdefault(lap_number, set()).add(number)
            lap_flags = by_lap.get(lap_number)
            if lap_flags:
                flags.update(lap_flags)
                cars.add(number)
        if flags:
            flag_laps[lap_number] = (flags, cars)
    flag_details = tuple(
        (lap, "/".join(sorted(info[0])), len(info[1]))
        for lap, info in sorted(flag_laps.items())
    )
    traffic_details = tuple((lap, len(cars)) for lap, cars in sorted(traffic_laps.items()))
    parts: list[str] = []
    for label, code in (("SC", "safety_car"), ("VSC", "virtual_safety_car"),
                        ("赤旗", "red_flag"), ("黄旗", "yellow_flag")):
        count = sum(1 for _, flags, _ in flag_details if code in flags.split("/"))
        if count:
            parts.append(f"{label} {count}周")
    if traffic_details:
        parts.append(f"渋滞 {len(traffic_details)}周")
    return flag_details, traffic_details, " / ".join(parts) if parts else "なし"


def compute_undercut_analysis(
        laps: pandas.DataFrame,
        driver_laps: Sequence[DriverLaps],
        traffic: Mapping[int, Mapping[int, float]],
        ranks: Mapping[str, int] | None = None,
        *,
        max_window_laps: int = MAX_WINDOW_LAPS,
        traffic_threshold: float = TRAFFIC_THRESHOLD,
) -> UndercutAnalysis:
    """Build all stop-gap variants and incomplete-candidate evidence."""
    by_driver = _row_index(laps)
    drivers = {dl.driver.number: dl for dl in driver_laps}
    stops = extract_pit_stops(laps, ranks)
    stops_by_driver: dict[int, list[PitStop]] = defaultdict(list)
    for stop in stops:
        stops_by_driver[stop.driver_number].append(stop)
    pitting = set(stops_by_driver)
    gaps = {
        (a.driver.number, b.driver.number): {
            item.lap_number: item for item in pair_gap_observations(a, b)
        }
        for a in driver_laps if a.driver.number in pitting
        for b in driver_laps if b.driver.number in pitting and a.driver.number != b.driver.number
    }

    candidates: list[UndercutCandidate] = []
    exclusions: list[UndercutExclusion] = []
    for a in stops:
        for b in stops:
            if b.driver_number == a.driver_number:
                continue
            if not a.in_lap < b.in_lap <= a.in_lap + max_window_laps:
                continue
            _evaluate_pair(
                a, b, by_driver, drivers, gaps, stops_by_driver, traffic,
                ranks, candidates, exclusions,
            )

    def sort_key(item: UndercutCandidate | UndercutExclusion) -> tuple[Any, ...]:
        return (
            item.a_in_lap if isinstance(item, UndercutExclusion) else item.stop_a.in_lap,
            item.b_in_lap if isinstance(item, UndercutExclusion) else item.stop_b.in_lap,
            (ranks or {}).get(str(item.driver_a), 10**6),
            (ranks or {}).get(str(item.driver_b), 10**6),
            item.driver_a, item.driver_b,
        )

    candidates.sort(key=sort_key)
    exclusions.sort(key=sort_key)
    variants = tuple(
        UndercutVariant(
            f"停止間隔 {width}周以内", width,
            tuple(item for item in candidates if item.stop_gap <= width),
        )
        for width in WINDOW_VARIANTS
    )
    return UndercutAnalysis(tuple(variants), tuple(exclusions), max_window_laps, traffic_threshold)


def _evaluate_pair(
        a: PitStop,
        b: PitStop,
        by_driver: Mapping[int, Mapping[int, pandas.Series]],
        drivers: Mapping[int, DriverLaps],
        gaps: Mapping[tuple[int, int], Mapping[int, Any]],
        stops_by_driver: Mapping[int, Sequence[PitStop]],
        traffic: Mapping[int, Mapping[int, float]],
        ranks: Mapping[str, int] | None,
        candidates: list[UndercutCandidate],
        exclusions: list[UndercutExclusion],
) -> None:
    """Measure one A-first stop pair, or record why it cannot be measured."""
    start_lap = a.in_lap - 1
    end_lap = b.out_lap
    if start_lap < 1 or a.driver_number not in drivers or b.driver_number not in drivers:
        return
    observations = gaps.get((a.driver_number, b.driver_number), {})
    base = observations.get(start_lap)
    post = observations.get(end_lap)
    if base is None or base.seconds is None or post is None or post.seconds is None:
        reason = (base.reason if base is not None and base.seconds is None
                  else post.reason if post is not None else "missing_gap")
        exclusions.append(UndercutExclusion(
            a.driver_number, b.driver_number, a.driver_name, b.driver_name,
            a.in_lap, b.in_lap, reason or "missing_gap",
        ))
        return
    crossings_a = _crossings(by_driver.get(a.driver_number, {}), start_lap, end_lap)
    crossings_b = _crossings(by_driver.get(b.driver_number, {}), start_lap, end_lap)
    if crossings_a is None or crossings_b is None:
        exclusions.append(UndercutExclusion(
            a.driver_number, b.driver_number, a.driver_name, b.driver_name,
            a.in_lap, b.in_lap, "missing_crossing",
        ))
        return
    totals_a = _segment_durations(crossings_a, start_lap, end_lap, stops_by_driver.get(a.driver_number, ()))
    totals_b = _segment_durations(crossings_b, start_lap, end_lap, stops_by_driver.get(b.driver_number, ()))
    if totals_a is None or totals_b is None:
        exclusions.append(UndercutExclusion(
            a.driver_number, b.driver_number, a.driver_name, b.driver_name,
            a.in_lap, b.in_lap, "invalid_pit_timing",
        ))
        return
    deltas = {phase: totals_a[phase] - totals_b[phase] for phase in PHASES}
    net_change = post.seconds - base.seconds
    if abs(sum(deltas.values()) - net_change) > 1e-6:
        exclusions.append(UndercutExclusion(
            a.driver_number, b.driver_number, a.driver_name, b.driver_name,
            a.in_lap, b.in_lap, "inconsistent_timing",
        ))
        return
    flag_laps, traffic_laps, note = _annotations(
        by_driver.get(a.driver_number, {}), by_driver.get(b.driver_number, {}),
        start_lap, end_lap, traffic,
    )
    if net_change < -0.0005:
        verdict = "A前進（アンダーカット）"
    elif net_change > 0.0005:
        verdict = "B前進（オーバーカット）"
    else:
        verdict = "ほぼ互角"
    name_a = drivers[a.driver_number].driver.name or a.driver_name
    name_b = drivers[b.driver_number].driver.name or b.driver_name
    candidates.append(UndercutCandidate(
        driver_a=a.driver_number, driver_b=b.driver_number,
        name_a=name_a, name_b=name_b, stop_a=a, stop_b=b,
        base_gap=base.seconds, post_gap=post.seconds, net_change=net_change,
        phase_deltas=deltas, verdict=verdict, note=note,
        flag_laps=flag_laps, traffic_laps=traffic_laps,
    ))


def _driver_label(number: int, name: str) -> str:
    return f"{name} ({number})" if name else str(number)


def _table_columns(candidates: Sequence[UndercutCandidate]) -> list[list[str]]:
    columns: list[list[str]] = [[] for _ in _HEADER]
    for item in candidates:
        values = (
            _driver_label(item.driver_a, item.name_a),
            _driver_label(item.driver_b, item.name_b),
            item.stop_a.label,
            item.stop_b.label,
            str(item.stop_gap),
            _seconds(item.base_gap),
            _seconds(item.phase_deltas["in_lap"]),
            _seconds(item.phase_deltas["pit_lane"]),
            _seconds(item.phase_deltas["out_lap"]),
            _seconds(item.phase_deltas["old_tyre"]),
            _seconds(item.phase_deltas["new_tyre"]),
            _seconds(item.post_gap),
            _seconds(item.net_change),
            item.verdict,
            item.note,
        )
        for column, value in zip(columns, values):
            column.append(value)
    return columns


def _evidence_meta(analysis: UndercutAnalysis) -> dict[str, Any]:
    return {
        "f1ExplorerKind": "undercut",
        "undercut": {
            "variants": [variant.label for variant in analysis.variants],
            "maxWindowLaps": analysis.max_window_laps,
            "trafficThreshold": analysis.traffic_threshold,
            "candidates": [
                {
                    "driverA": item.driver_a,
                    "driverB": item.driver_b,
                    "nameA": item.name_a,
                    "nameB": item.name_b,
                    "aInLap": item.stop_a.in_lap,
                    "bInLap": item.stop_b.in_lap,
                    "lapRange": [item.stop_a.in_lap - 1, item.stop_b.out_lap],
                    "aStop": item.stop_a.label,
                    "bStop": item.stop_b.label,
                    "flagLaps": [{"lap": lap, "flags": flags, "cars": cars}
                                 for lap, flags, cars in item.flag_laps],
                    "trafficLaps": [{"lap": lap, "cars": cars}
                                    for lap, cars in item.traffic_laps],
                    "note": item.note,
                }
                for variant in analysis.variants for item in variant.candidates
                if variant.max_stop_gap == analysis.max_window_laps
            ],
            "exclusions": [
                {
                    "driverA": item.driver_a,
                    "driverB": item.driver_b,
                    "nameA": item.name_a,
                    "nameB": item.name_b,
                    "aInLap": item.a_in_lap,
                    "bInLap": item.b_in_lap,
                    "reason": item.reason,
                }
                for item in analysis.exclusions
            ],
        },
    }


def build_undercut_figure(analysis: UndercutAnalysis) -> go.Figure:
    """Build the offline Plotly table with stop-gap filter menus."""
    initial = analysis.variants[-1]
    buttons = [
        {
            "label": variant.label,
            "method": "update",
            "args": [{"cells.values": _table_columns(variant.candidates)}],
        }
        for variant in analysis.variants
    ]
    layout: dict[str, Any] = {
        "autosize": True,
        "margin": go.layout.Margin(autoexpand=True),
        "meta": _evidence_meta(analysis),
    }
    if len(buttons) > 1:
        layout["updatemenus"] = [{
            "buttons": buttons,
            "type": "dropdown",
            "direction": "right",
            "x": 0,
            "y": 1.14,
            "xanchor": "left",
            "active": len(buttons) - 1,
        }]
    figure = go.Figure(data=[go.Table(
        header=go.table.Header(
            values=list(_HEADER), fill=go.table.header.Fill(color="lightgrey"), align="center"),
        cells=go.table.Cells(values=_table_columns(initial.candidates), align="center"),
    )])
    figure.update_layout(**layout)
    return figure


__all__ = [
    "MAX_WINDOW_LAPS",
    "PHASES",
    "TRAFFIC_THRESHOLD",
    "UndercutAnalysis",
    "UndercutCandidate",
    "UndercutExclusion",
    "UndercutVariant",
    "PitStop",
    "build_undercut_figure",
    "compute_undercut_analysis",
    "extract_pit_stops",
]
