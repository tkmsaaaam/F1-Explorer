"""Attack-lap execution per qualifying segment (Q-27).

An attack is a timed lap without pit in/out whose time is within 107% of the
driver's own fastest such lap in the same segment.  In the 2026 sessions that
threshold sits in the gap between push laps and cool-down or charge laps.
Every untaken lap keeps a reason code, and missing values stay missing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

import pandas
import plotly.graph_objects as go
from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.driver_numbers import driver_number_key
from f1_explorer.qualifying_periods import QualifyingPeriods, available_periods, qualifying_periods
from f1_explorer.scalars import optional_positive_seconds, positive_integer
from f1_explorer.session_quality import loaded_attribute
from f1_explorer.visualizations.output import WarningLoggerLike, resolve_output_dir, save_plotly
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key
from f1_explorer.visualizations.variant_table import variant_table_figure

tracer = trace.get_tracer(__name__)

ATTACK_RATIO = 1.07
FINAL_SEGMENT_CARS = 10
_TIE_SECONDS = 0.0005
_SECTORS = ("Sector1Time", "Sector2Time", "Sector3Time")
_MISSING = "—"
_HEADER = (
    "順位", "車両", "有効 / 削除", "区分タイム [s]", "理論差 [s]",
    "S1損失 [s]", "S2損失 [s]", "S3損失 [s]", "最終改善 [s]",
    "S1再現性 [s]", "S2再現性 [s]", "S3再現性 [s]", "突破線差 [s]", "結果",
)
_COLUMN_WIDTHS = (0.5, 1, 0.9, 1.1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2.2)

Triple = tuple[float | None, float | None, float | None]
_NO_SECTORS: Triple = (None, None, None)


@dataclass(frozen=True, slots=True)
class FlyingLap:
    """One timed lap without pit in/out; no reasons means a valid attack."""

    lap_number: int | None
    seconds: float
    sectors: Triple
    deleted: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AttackMetrics:
    """What one driver's laps show without comparing other drivers."""

    valid: int
    best: float | None
    ideal: float | None
    ideal_gap: float | None
    sector_losses: Triple
    final_improvement: float | None
    final_deleted: bool
    repeatability: Triple


@dataclass(frozen=True, slots=True)
class AttackRow:
    """One driver's attacks in one segment."""

    driver_number: str
    driver_name: str
    rank: int | None
    segment_time: float | None
    official_time: float | None
    deleted: int | None
    metrics: AttackMetrics
    cutline_gap: float | None
    advanced: bool | None
    ideal_would_advance: bool
    laps: tuple[FlyingLap, ...]


@dataclass(frozen=True, slots=True)
class Cutline:
    """Slowest advancing time, or the reason it cannot be established."""

    rank: int | None
    seconds: float | None
    driver_name: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class SegmentAttacks:
    label: str
    cutline: Cutline
    rows: tuple[AttackRow, ...]


def _present(value: object) -> bool:
    return value is not None and not bool(pandas.isna(value))


def _true(value: object) -> bool:
    return _present(value) and bool(value)


def advancing_cars(entrants: int, segment_index: int) -> int | None:
    """Cars that advance from Q1 (index 0) or Q2 (index 1).

    Q3 takes ten cars and the rest are eliminated evenly over Q1 and Q2.
    Teams enter two cars, so an odd count means one entered car is missing.
    """
    if segment_index not in (0, 1) or entrants <= FINAL_SEGMENT_CARS:
        return None
    entries = entrants + entrants % 2
    return FINAL_SEGMENT_CARS if segment_index == 1 else (
        FINAL_SEGMENT_CARS + (entries - FINAL_SEGMENT_CARS) // 2)


def flying_laps(laps: pandas.DataFrame) -> list[FlyingLap]:
    """Classify one driver's timed non-pit laps of one segment in running order."""
    rows = []
    for row in laps.to_dict("records"):
        seconds = optional_positive_seconds(row.get("LapTime"))
        if seconds is None or _present(row.get("PitInTime")) or _present(row.get("PitOutTime")):
            continue
        rows.append((row, seconds))
    if not rows:
        return []
    limit = min(seconds for _, seconds in rows) * ATTACK_RATIO
    result = []
    for row, seconds in rows:
        deleted = _true(row.get("Deleted"))
        reasons = []
        if seconds > limit:
            reasons.append("not_attack")
        if deleted:
            reasons.append("deleted")
        if not _true(row.get("IsAccurate")):
            reasons.append("inaccurate")
        s1, s2, s3 = (optional_positive_seconds(row.get(column)) for column in _SECTORS)
        result.append(FlyingLap(positive_integer(row.get("LapNumber")), seconds, (s1, s2, s3),
                                deleted, tuple(reasons)))
    return sorted(result, key=lambda lap: lap.lap_number if lap.lap_number is not None else 10**6)


def _per_sector(laps: Sequence[FlyingLap], minimum: int, function: Callable[[list[float]], float]) -> Triple:
    values = []
    for index in range(3):
        times = [time for lap in laps if (time := lap.sectors[index]) is not None]
        values.append(function(times) if len(times) >= minimum else None)
    return values[0], values[1], values[2]


def _measure(laps: Sequence[FlyingLap], segment_time: float | None) -> AttackMetrics:
    """Compute the attack metrics that need no other driver."""
    valid = [lap for lap in laps if not lap.reasons]
    # A slow lap can still hold a personal best sector before it was abandoned.
    sector_bests = _per_sector(
        [lap for lap in laps if not {"deleted", "inaccurate"} & set(lap.reasons)], 1, min)
    fastest = min(valid, key=lambda lap: lap.seconds) if valid else None
    s1, s2, s3 = sector_bests
    ideal = s1 + s2 + s3 if s1 is not None and s2 is not None and s3 is not None else None
    ideal_gap, losses = None, _NO_SECTORS
    # Compare only when the best valid attack is the lap behind the segment time:
    # an inaccurate lap or an official time has no trustworthy sectors.
    if fastest is not None and segment_time is not None and abs(fastest.seconds - segment_time) <= _TIE_SECONDS:
        ideal_gap = fastest.seconds - ideal if ideal is not None else None
        l1, l2, l3 = (
            None if own is None or best is None else own - best
            for own, best in zip(fastest.sectors, sector_bests))
        losses = (l1, l2, l3)

    attacks = [lap for lap in laps if "not_attack" not in lap.reasons]
    # Without every lap number the running order, and so the final attack, is unknown.
    ordered = all(lap.lap_number is not None for lap in attacks)
    last = attacks[-1] if attacks and ordered else None
    earlier = [lap.seconds for lap in attacks[:-1] if not lap.reasons]
    improvement = min(earlier) - last.seconds if last is not None and not last.reasons and earlier else None
    return AttackMetrics(
        valid=len(valid),
        best=fastest.seconds if fastest is not None else None,
        ideal=ideal,
        ideal_gap=ideal_gap,
        sector_losses=losses,
        final_improvement=improvement,
        final_deleted=last is not None and last.deleted,
        repeatability=_per_sector(valid, 2, lambda times: median(times) - min(times)),
    )


def _official_times(results: object, column: str) -> dict[str, float]:
    if not isinstance(results, pandas.DataFrame) or not {"DriverNumber", column} <= set(results.columns):
        return {}
    times = {}
    for number, value in zip(results["DriverNumber"], results[column]):
        key, seconds = driver_number_key(number), optional_positive_seconds(value)
        if key is not None and seconds is not None:
            times[key] = seconds
    return times


def _cutline(ranking: Sequence[str], times: Mapping[str, float], names: Mapping[str, str],
             cars: int | None, next_runners: set[str]) -> Cutline:
    if cars is None:
        return Cutline(None, None, "", "no_cutline")
    if len(ranking) < cars:
        return Cutline(cars, None, "", "too_few_times")
    if next_runners - set(ranking[:cars]):
        return Cutline(cars, None, "", "inconsistent_advancers")
    number = ranking[cars - 1]
    return Cutline(cars, times[number], names.get(number, number), None)


def _numbered_groups(laps: pandas.DataFrame) -> dict[str, pandas.DataFrame]:
    groups = laps.groupby(laps["DriverNumber"].map(driver_number_key), sort=False)
    return {str(number): group for number, group in groups}


def _deletion_known(laps: pandas.DataFrame) -> bool:
    return "Deleted" in laps and bool(laps["Deleted"].notna().any())


def _segment_times(flying: Mapping[str, Sequence[FlyingLap]], official: Mapping[str, float],
                   judged: set[str]) -> dict[str, float]:
    """Take each car's fastest undeleted lap, then fill the gaps from results.

    FastF1 results drop a disqualified car's times, and can hold an outdated
    time, so laps decide who set the cutline.  A car without any deletion data
    keeps its official time, because its fastest lap may have been deleted.
    """
    times = dict(official)
    for number, laps in flying.items():
        counted = [lap.seconds for lap in laps if not lap.deleted]
        if counted and (number in judged or number not in official):
            times[number] = min(counted)
    return times


def _attack_row(number: str, name: str, laps: Sequence[FlyingLap], *, judged: bool, rank: int | None,
                segment_time: float | None, official_time: float | None, cutline: Cutline) -> AttackRow:
    """Combine one car's own metrics with its standing against the cutline."""
    metrics = _measure(laps, segment_time)
    gap, advanced, ideal_would_advance = None, None, False
    if cutline.seconds is not None and cutline.rank is not None:
        gap = segment_time - cutline.seconds if segment_time is not None else None
        advanced = rank is not None and rank <= cutline.rank
        ideal_would_advance = (not advanced and metrics.ideal is not None
                               and metrics.ideal < cutline.seconds - _TIE_SECONDS)
    return AttackRow(
        driver_number=number, driver_name=name, rank=rank, segment_time=segment_time, official_time=official_time,
        deleted=sum(lap.deleted and "not_attack" not in lap.reasons for lap in laps) if judged else None,
        metrics=metrics, cutline_gap=gap, advanced=advanced, ideal_would_advance=ideal_would_advance,
        laps=tuple(laps),
    )


def compute_attacks(periods: QualifyingPeriods, results: object, entrants: int,
                    ranks: dict[str, int]) -> tuple[SegmentAttacks, ...]:
    """Measure every held segment against its own cutline."""
    grouped = [None if laps is None or laps.empty else _numbered_groups(laps) for _, laps in periods]
    segments = []
    for index, ((label, _), groups) in enumerate(zip(periods, grouped)):
        if groups is None:
            continue
        official = _official_times(results, f"Q{index + 1}")
        flying = {number: flying_laps(laps) for number, laps in groups.items()}
        judged = {number for number, laps in groups.items() if _deletion_known(laps)}
        names = {number: str(name) for number, laps in groups.items()
                 if "Driver" in laps and _present(name := laps["Driver"].iloc[0])}
        times = _segment_times(flying, official, judged)
        ranking = sorted(times, key=lambda number: (times[number], driver_sort_key(number, ranks)))
        positions = {number: rank for rank, number in enumerate(ranking, start=1)}
        following = grouped[index + 1] if index + 1 < len(grouped) else None
        cutline = _cutline(ranking, times, names, advancing_cars(entrants, index), set(following or ()))
        untimed = sorted(set(groups) - set(times), key=lambda number: driver_sort_key(number, ranks))
        segments.append(SegmentAttacks(label, cutline, tuple(
            _attack_row(number, names.get(number, ""), flying.get(number, ()), judged=number in judged,
                        rank=positions.get(number), segment_time=times.get(number),
                        official_time=official.get(number), cutline=cutline)
            for number in [*ranking, *untimed])))
    return tuple(segments)


def _number(value: float | None, *, signed: bool = False) -> str:
    if value is None:
        return _MISSING
    # Adding zero turns a rounded negative zero into a plain zero.
    return f"{round(value, 3) + 0.0:{'+' if signed else ''}.3f}"


def _outcome(row: AttackRow) -> str:
    if row.advanced is None:
        return _MISSING
    if row.rank is None:
        return "タイムなし"
    if row.advanced:
        return "突破"
    return "敗退（理論ベストは突破圏内）" if row.ideal_would_advance else "敗退"


def _table_columns(segment: SegmentAttacks) -> list[list[str]]:
    columns: list[list[str]] = [[] for _ in _HEADER]
    for row in segment.rows:
        values = (
            str(row.rank) if row.rank is not None else _MISSING,
            f"{row.driver_name} ({row.driver_number})" if row.driver_name else row.driver_number,
            f"{row.metrics.valid} / {row.deleted if row.deleted is not None else _MISSING}",
            _number(row.segment_time),
            _number(row.metrics.ideal_gap),
            *(_number(value) for value in row.metrics.sector_losses),
            "削除" if row.metrics.final_deleted else _number(row.metrics.final_improvement, signed=True),
            *(_number(value) for value in row.metrics.repeatability),
            _number(row.cutline_gap, signed=True),
            _outcome(row),
        )
        for column, value in zip(columns, values):
            column.append(value)
    return columns


def _evidence(segments: Sequence[SegmentAttacks]) -> dict[str, Any]:
    return {
        "cutlines": [
            {"segment": segment.label, "rank": segment.cutline.rank, "seconds": segment.cutline.seconds,
             "driver": segment.cutline.driver_name, "reason": segment.cutline.reason}
            for segment in segments
        ],
        "exclusions": [
            {"segment": segment.label, "number": row.driver_number, "driver": row.driver_name,
             "lap": lap.lap_number, "seconds": lap.seconds, "reasons": list(lap.reasons)}
            for segment in segments for row in segment.rows for lap in row.laps if lap.reasons
        ],
        "officialDifferences": [
            {"segment": segment.label, "number": row.driver_number, "driver": row.driver_name,
             "laps": row.segment_time, "official": row.official_time}
            for segment in segments for row in segment.rows
            if row.segment_time is not None and (
                row.official_time is None or abs(row.segment_time - row.official_time) > _TIE_SECONDS)
        ],
    }


def build_attack_figure(segments: Sequence[SegmentAttacks]) -> go.Figure:
    """Build the offline table with one menu entry per held segment."""
    return variant_table_figure(
        _HEADER, [(segment.label, _table_columns(segment)) for segment in segments],
        {"f1ExplorerKind": "qualifyingAttack", "qualifyingAttack": _evidence(segments)},
        column_widths=_COLUMN_WIDTHS, show_single_menu=True)


@tracer.start_as_current_span("qualifying_attack")
def execute(session: Session, log: WarningLoggerLike, output_dir: str | Path,
            *, periods: QualifyingPeriods | None = None) -> None:
    """Build the Q-27 card, or skip it when no segment holds an attack."""
    if periods is None:
        periods = qualifying_periods(session)
    if not available_periods(periods):
        log.info("Skipping qualifying attacks: segments are unavailable")
        return
    results = loaded_attribute(session, "results")
    entrants = len(results) if isinstance(results, pandas.DataFrame) and not results.empty else len(session.drivers)
    segments = compute_attacks(periods, results, entrants, driver_order(session))
    if not any(row.laps for segment in segments for row in segment.rows):
        log.info("Skipping qualifying attacks: no timed attack laps")
        return
    save_plotly(build_attack_figure(segments), resolve_output_dir(session, output_dir) / "attack_execution.png",
                log, width=1920, height=1080)


__all__ = [
    "ATTACK_RATIO", "AttackMetrics", "AttackRow", "Cutline", "FlyingLap", "SegmentAttacks",
    "advancing_cars", "build_attack_figure", "compute_attacks", "execute", "flying_laps",
]
