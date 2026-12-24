"""Race-pace comparison by driver, stint, and compound.

Lap filtering, comparison alignment, and summary statistics are pure functions
over FastF1 lap rows and the shared ``GapObservation`` series.  Every exclusion
is retained as a reason code so the report can show why a lap did not count.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, Sequence

import pandas
import plotly.graph_objects as go
from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.scalars import as_float, as_int, as_seconds, positive_integer
from f1_explorer.visualizations.output import WarningLoggerLike, resolve_output_dir, save_plotly
from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.race_metrics import GapObservation, GapObservationsByDriver, gap_observations_all
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key

tracer = trace.get_tracer(__name__)

TRAFFIC_GAP_SECONDS = 1.0
MIN_STINT_LAPS_FOR_ALIGNMENT = 3
_MISSING = "—"
_HEADER = (
    "車両", "Stint", "コンパウンド", "採用周回数",
    "中央値 [s]", "ベスト [s]", "ばらつき (IQR [s])", "基準車との差 [s]",
)


@dataclass(frozen=True, slots=True)
class PaceLap:
    """One classified race lap with its base exclusion reasons."""

    driver_number: int
    driver_name: str
    lap_number: int | None
    lap_time: float | None
    stint: int | None
    compound: str
    tyre_life: float | None
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PaceVariant:
    """One selectable comparison condition in the report menu."""

    key: str
    label: str
    align_lap: bool
    align_tyre: bool
    exclude_traffic: bool


@dataclass(frozen=True, slots=True)
class AlignmentWindow:
    """Compound-wide overlap used to align laps and tyre life."""

    lap_range: tuple[int, int] | None
    tyre_life_range: tuple[float, float] | None


@dataclass(frozen=True, slots=True)
class PaceGroup:
    """Statistics for one (driver, stint, compound) group under a variant."""

    driver_number: int
    driver_name: str
    stint: int | None
    compound: str
    adopted_laps: tuple[int, ...]
    median: float | None
    best: float | None
    iqr: float | None
    delta: float | None


@dataclass(frozen=True, slots=True)
class PaceTable:
    """All groups and alignment windows for one variant."""

    variant: PaceVariant
    groups: tuple[PaceGroup, ...]
    windows: tuple[tuple[str, AlignmentWindow], ...]


@dataclass(frozen=True, slots=True)
class PaceAnalysis:
    """Complete data backing the interactive race-pace card."""

    records: tuple[PaceLap, ...]
    traffic: dict[int, dict[int, float]]
    traffic_threshold: float
    reference_number: int | None
    reference_name: str | None
    tables: tuple[PaceTable, ...]


VARIANTS: tuple[PaceVariant, ...] = (
    PaceVariant("aligned-both-no-traffic", "周回範囲＋タイヤ使用周回数をそろえる・トラフィック除外なし",
                True, True, False),
    PaceVariant("aligned-both-traffic", "周回範囲＋タイヤ使用周回数をそろえる・トラフィック除外あり",
                True, True, True),
    PaceVariant("aligned-lap-no-traffic", "周回範囲をそろえる・トラフィック除外なし",
                True, False, False),
    PaceVariant("aligned-lap-traffic", "周回範囲をそろえる・トラフィック除外あり",
                True, False, True),
    PaceVariant("raw-no-traffic", "補正なし・トラフィック除外なし",
                False, False, False),
    PaceVariant("raw-traffic", "補正なし・トラフィック除外あり",
                False, False, True),
)


def _present_and_true(value: object) -> bool:
    return not pandas.isna(value) and bool(value)


def _present_and_false(value: object) -> bool:
    return not pandas.isna(value) and not bool(value)


def _optional_int(value: object) -> int | None:
    if value is None or pandas.isna(value):
        return None
    try:
        number = as_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if isfinite(number) and number.is_integer() else None


def _optional_positive_float(value: object) -> float | None:
    if value is None or pandas.isna(value):
        return None
    try:
        number = as_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) and number > 0 else None


def _optional_lap_time(value: object) -> float | None:
    if value is None or pandas.isna(value):
        return None
    try:
        number = as_seconds(value)
    except TypeError:
        return None
    return number if isfinite(number) and number > 0 else None


def _status_reasons(value: object) -> tuple[str, ...]:
    """Translate FastF1's concatenated TrackStatus digits into flag reasons.

    FastF1 stores the statuses seen during a lap as digits such as ``1``,
    ``12`` (Yellow then AllClear), or ``671`` (VSC ending, VSC, AllClear).
    Only a pure ``1``/``1.0`` lap is green running.
    """
    if value is None or pandas.isna(value):
        return ()
    text = str(value).strip()
    if text in {"1", "1.0"}:
        return ()
    codes = {char for char in text if char.isdigit()}
    if not codes:
        return ("track_status",)
    reasons: list[str] = []
    if codes & {"3", "5"}:
        reasons.append("red_flag")
    if "4" in codes:
        reasons.append("safety_car")
    if codes & {"6", "7"}:
        reasons.append("virtual_safety_car")
    if "2" in codes:
        reasons.append("yellow_flag")
    if codes - {"1", "2", "3", "4", "5", "6", "7"}:
        reasons.append("track_status")
    return tuple(reasons) or ("track_status",)


def classify_lap(row: pandas.Series) -> PaceLap | None:
    """Classify one FastF1 lap row, preserving every exclusion reason."""
    driver_number = positive_integer(row.get("DriverNumber"))
    if driver_number is None:
        return None
    raw_driver = row.get("Driver")
    driver_name = "" if raw_driver is None or pandas.isna(raw_driver) else str(raw_driver)
    lap_number = positive_integer(row.get("LapNumber"))
    lap_time = _optional_lap_time(row.get("LapTime"))
    compound = row.get("Compound")
    compound_name = "不明" if compound is None or pandas.isna(compound) else str(compound).upper() or "不明"

    reasons: list[str] = []
    if lap_number is None or lap_time is None:
        reasons.append("missing")
    if lap_number == 1:
        reasons.append("start")
    if _present_and_true(row.get("PitInTime")) or _present_and_true(row.get("PitOutTime")):
        reasons.append("pit")
    if _present_and_true(row.get("Deleted")):
        reasons.append("deleted")
    if _present_and_false(row.get("IsAccurate")):
        reasons.append("inaccurate")
    reasons.extend(_status_reasons(row.get("TrackStatus")))

    return PaceLap(
        driver_number=driver_number,
        driver_name=driver_name,
        lap_number=lap_number,
        lap_time=lap_time,
        stint=_optional_int(row.get("Stint")),
        compound=compound_name,
        tyre_life=_optional_positive_float(row.get("TyreLife")),
        reasons=tuple(reasons),
    )


def classify_laps(laps: pandas.DataFrame) -> tuple[PaceLap, ...]:
    """Classify all lap rows in their input order."""
    if "DriverNumber" not in laps.columns:
        return ()
    records = [classify_lap(row) for _, row in laps.iterrows()]
    return tuple(record for record in records if record is not None)


def traffic_flags(
    records: Sequence[PaceLap],
    gaps_ahead: GapObservationsByDriver,
    *,
    threshold: float = TRAFFIC_GAP_SECONDS,
) -> dict[int, dict[int, float]]:
    """Find laps with a close same-lap crossing to the car ahead.

    ``gaps_ahead`` comes from ``gap_observations_all(..., ahead=True)``: it is
    the difference between same-lap crossing timestamps, not the on-track
    distance or the official live gap.  Only otherwise clean laps are flagged
    so that a single lap is never counted twice in the evidence.
    """
    by_driver: dict[int, dict[int, GapObservation]] = {
        number: {item.lap_number: item for item in observations}
        for number, observations in gaps_ahead.items()
    }
    flags: dict[int, dict[int, float]] = {}
    for record in records:
        if record.lap_number is None or record.reasons:
            continue
        observation = by_driver.get(record.driver_number, {}).get(record.lap_number)
        if observation is None or observation.seconds is None:
            continue
        gap = observation.seconds
        if isfinite(gap) and 0 <= gap < threshold:
            flags.setdefault(record.driver_number, {})[record.lap_number] = gap
    return flags


def _percentile(ordered: list[float], fraction: float) -> float:
    """Linearly interpolated percentile over a sorted, non-empty list."""
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _overlap_range(values: list[tuple[float, float]]) -> tuple[float, float] | None:
    if not values:
        return None
    low = max(item[0] for item in values)
    high = min(item[1] for item in values)
    return (low, high) if low <= high else None


def _compute_window(
    groups: dict[tuple[int, int | None, str], list[PaceLap]],
    traffic: dict[int, dict[int, float]],
    *,
    exclude_traffic: bool,
    align_lap: bool,
    align_tyre: bool,
) -> dict[str, AlignmentWindow]:
    """Compute the common lap and tyre-life overlap for each compound.

    Lap numbers are pooled per driver across all of that driver's stints, and
    drivers with fewer than half of the race's recorded lap distance (for
    example early retirements) do not set the shared window.  Tyre-life
    overlap is computed per compound over stints with enough clean laps to
    represent a representative tyre-age range; shorter stints are still shown
    but do not dictate the common window.
    """
    eligible: dict[tuple[int, int | None, str], list[PaceLap]] = {}
    for key, laps in groups.items():
        clean = [
            lap for lap in laps
            if not lap.reasons
            and lap.lap_number is not None
            and lap.lap_time is not None
            and not (exclude_traffic and lap.lap_number in traffic.get(lap.driver_number, {}))
        ]
        if clean:
            eligible[key] = clean

    by_driver: dict[int, list[int]] = defaultdict(list)
    for (driver_number, _, _), laps in eligible.items():
        by_driver[driver_number].extend(
            lap.lap_number for lap in laps if lap.lap_number is not None
        )
    max_lap = max((max(numbers) for numbers in by_driver.values() if numbers), default=0)
    cohort = [
        (min(numbers), max(numbers))
        for numbers in by_driver.values()
        if numbers and max(numbers) >= max_lap * 0.5
    ]
    common_lap = _overlap_range(cohort) if align_lap else None
    lap_range = None if common_lap is None else (int(common_lap[0]), int(common_lap[1]))

    compounds = {key[2] for key in eligible}
    windows: dict[str, AlignmentWindow] = {}
    for compound in compounds:
        tyre_bounds: list[tuple[float, float]] = []
        for key, laps in eligible.items():
            if key[2] != compound or len(laps) < MIN_STINT_LAPS_FOR_ALIGNMENT:
                continue
            ages = [lap.tyre_life for lap in laps if lap.tyre_life is not None]
            if ages:
                tyre_bounds.append((min(ages), max(ages)))
        tyre_range = _overlap_range(tyre_bounds) if align_tyre else None
        windows[compound] = AlignmentWindow(lap_range=lap_range, tyre_life_range=tyre_range)
    return windows


def _compute_variant(
    records: Sequence[PaceLap],
    traffic: dict[int, dict[int, float]],
    ranks: dict[str, int],
    reference_number: int | None,
    variant: PaceVariant,
) -> PaceTable:
    """Compute all group statistics for one selectable comparison condition."""
    groups: dict[tuple[int, int | None, str], list[PaceLap]] = defaultdict(list)
    for record in records:
        groups[(record.driver_number, record.stint, record.compound)].append(record)

    windows = _compute_window(
        groups, traffic,
        exclude_traffic=variant.exclude_traffic,
        align_lap=variant.align_lap,
        align_tyre=variant.align_tyre,
    )

    adopted: dict[tuple[int, int | None, str], list[PaceLap]] = {}
    for key, laps in groups.items():
        window = windows.get(key[2])
        selected: list[PaceLap] = []
        for lap in laps:
            if lap.reasons or lap.lap_number is None or lap.lap_time is None:
                continue
            if variant.exclude_traffic and lap.lap_number in traffic.get(lap.driver_number, {}):
                continue
            if variant.align_lap:
                if window is None or window.lap_range is None:
                    continue
                low, high = window.lap_range
                if not low <= lap.lap_number <= high:
                    continue
            if variant.align_tyre:
                if window is None or window.tyre_life_range is None:
                    continue
                if lap.tyre_life is None:
                    continue
                low, high = window.tyre_life_range
                if not low <= lap.tyre_life <= high:
                    continue
            selected.append(lap)
        adopted[key] = selected

    reference_times: dict[str, list[float]] = defaultdict(list)
    if reference_number is not None:
        for (driver_number, _, compound), laps in adopted.items():
            if driver_number != reference_number:
                continue
            reference_times[compound].extend(
                lap.lap_time for lap in laps if lap.lap_time is not None
            )
    reference_medians = {
        compound: _percentile(sorted(times), 0.5)
        for compound, times in reference_times.items() if times
    }

    ordered_keys = sorted(
        adopted,
        key=lambda key: (
            driver_sort_key(key[0], ranks),
            key[1] if key[1] is not None else 10**6,
            key[2],
        ),
    )
    result: list[PaceGroup] = []
    for key in ordered_keys:
        driver_number, stint, compound = key
        laps = adopted[key]
        times = sorted(lap.lap_time for lap in laps if lap.lap_time is not None)
        median = _percentile(times, 0.5) if times else None
        best = times[0] if times else None
        iqr = _percentile(times, 0.75) - _percentile(times, 0.25) if len(times) >= 2 else None
        reference = reference_medians.get(compound)
        delta = median - reference if median is not None and reference is not None else None
        group_records = groups[key]
        result.append(PaceGroup(
            driver_number=driver_number,
            driver_name=group_records[0].driver_name if group_records else "",
            stint=stint,
            compound=compound,
            adopted_laps=tuple(lap.lap_number for lap in laps if lap.lap_number is not None),
            median=median,
            best=best,
            iqr=iqr,
            delta=delta,
        ))
    return PaceTable(
        variant=variant,
        groups=tuple(result),
        windows=tuple(sorted(windows.items())),
    )


def reference_from_order(ranks: dict[str, int]) -> tuple[int | None, str | None]:
    """Return the result-order winner's car number."""
    if not ranks:
        return None, None
    key = min(ranks, key=lambda item: (ranks[item], item))
    try:
        return int(key), None
    except ValueError:
        return None, None


def compute_pace_analysis(
    records: Sequence[PaceLap],
    gaps_ahead: GapObservationsByDriver,
    ranks: dict[str, int],
    *,
    reference_number: int | None = None,
    traffic_threshold: float = TRAFFIC_GAP_SECONDS,
) -> PaceAnalysis:
    """Build every selectable variant of the pace comparison."""
    traffic = traffic_flags(records, gaps_ahead, threshold=traffic_threshold)
    if reference_number is None:
        reference_number, _ = reference_from_order(ranks)
    reference_name = ""
    for record in records:
        if record.driver_number == reference_number and record.driver_name:
            reference_name = record.driver_name
            break
    tables = tuple(
        _compute_variant(records, traffic, ranks, reference_number, variant)
        for variant in VARIANTS
    )
    return PaceAnalysis(
        records=tuple(records),
        traffic=traffic,
        traffic_threshold=traffic_threshold,
        reference_number=reference_number,
        reference_name=reference_name or None,
        tables=tables,
    )


def _format_seconds(value: float | None, *, sign: bool = False) -> str:
    if value is None or not isfinite(value):
        return _MISSING
    return f"{value:+.3f}" if sign else f"{value:.3f}"


def _table_columns(table: PaceTable) -> list[list[str]]:
    """Render one variant as Plotly table cell columns."""
    rows = [[], [], [], [], [], [], [], []]
    for group in table.groups:
        label = f"{group.driver_name} ({group.driver_number})" if group.driver_name else str(group.driver_number)
        values = (
            label,
            str(group.stint) if group.stint is not None else "不明",
            group.compound,
            str(len(group.adopted_laps)),
            _format_seconds(group.median),
            _format_seconds(group.best),
            _format_seconds(group.iqr),
            _format_seconds(group.delta, sign=True),
        )
        for column, value in zip(rows, values):
            column.append(value)
    return rows


def _evidence_meta(analysis: PaceAnalysis) -> dict[str, Any]:
    """Serialize exclusion reasons and alignment ranges for offline details."""
    windows = [
        {
            "variant": table.variant.label,
            "compound": compound,
            "lap_range": list(window.lap_range) if window.lap_range is not None else None,
            "tyre_life_range": list(window.tyre_life_range) if window.tyre_life_range is not None else None,
        }
        for table in analysis.tables
        for compound, window in table.windows
    ]
    exclusions = []
    for record in analysis.records:
        gap = analysis.traffic.get(record.driver_number, {}).get(record.lap_number) if record.lap_number is not None else None
        if not record.reasons and gap is None:
            continue
        reasons = list(record.reasons)
        if gap is not None:
            reasons.append("traffic")
        exclusions.append({
            "number": record.driver_number,
            "driver": record.driver_name,
            "lap": record.lap_number,
            "stint": record.stint,
            "compound": record.compound,
            "reasons": reasons,
            "detail": f"前走車との同ラップ差 {gap:.3f} s" if gap is not None else "",
        })
    return {
        "f1ExplorerKind": "racePace",
        "racePace": {
            "reference": {"number": analysis.reference_number, "name": analysis.reference_name},
            "traffic_threshold": analysis.traffic_threshold,
            "windows": windows,
            "exclusions": exclusions,
        },
    }


def build_pace_figure(analysis: PaceAnalysis) -> go.Figure:
    """Build the interactive table with condition and traffic toggles."""
    columns = _table_columns(analysis.tables[0])
    buttons = [
        {
            "label": table.variant.label,
            "method": "update",
            "args": [{"cells.values": _table_columns(table)}],
        }
        for table in analysis.tables
    ]
    figure = go.Figure(data=[go.Table(
        header=go.table.Header(
            values=list(_HEADER), fill=go.table.header.Fill(color="lightgrey"), align="center"),
        cells=go.table.Cells(values=columns, align="center"),
    )])
    figure.update_layout(
        autosize=True,
        margin=go.layout.Margin(autoexpand=True),
        updatemenus=[{
            "buttons": buttons,
            "type": "dropdown",
            "direction": "right",
            "x": 0,
            "y": 1.14,
            "xanchor": "left",
            "active": 0,
        }],
        meta=_evidence_meta(analysis),
    )
    return figure


@tracer.start_as_current_span("race_pace")
def execute(session: Session, log: WarningLoggerLike, output_dir: str | Path) -> None:
    """Build the R-18 pace comparison card, or skip when no lap times exist."""
    records = classify_laps(session.laps)
    if not any(record.lap_time is not None for record in records):
        log.info("Skipping race_pace: no finite lap time")
        return
    gaps_ahead = gap_observations_all(make_driver_laps_set(session.laps), ahead=True)
    analysis = compute_pace_analysis(records, gaps_ahead, driver_order(session))
    figure = build_pace_figure(analysis)
    output_path = resolve_output_dir(session, output_dir) / "race_pace.png"
    save_plotly(figure, output_path, log, width=1920, height=1080)


__all__ = [
    "TRAFFIC_GAP_SECONDS",
    "VARIANTS",
    "AlignmentWindow",
    "PaceAnalysis",
    "PaceGroup",
    "PaceLap",
    "PaceTable",
    "PaceVariant",
    "build_pace_figure",
    "classify_lap",
    "classify_laps",
    "compute_pace_analysis",
    "execute",
    "reference_from_order",
    "traffic_flags",
]
