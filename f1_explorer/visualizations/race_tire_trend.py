"""Per-stint pace change against tyre life in Race/Sprint reports (R-20).

Reuses R-18's lap classification and traffic estimate so excluded laps and
their reason codes stay consistent across race-pace analyses.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Sequence

from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.visualizations.output import WarningLoggerLike, resolve_output_dir, save_plotly
from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.race_metrics import gap_observations_all
from f1_explorer.visualizations.race_pace import (
    PaceLap, classify_laps, traffic_flags,
)
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key
from f1_explorer.visualizations.tire_pace_trend import (
    TrendAnalysis, TrendExclusion, TrendPoint, TrendRow, TrendTable,
    build_trend_figure, fit_linear_trend,
)

tracer = trace.get_tracer(__name__)

_VARIANTS = (
    ("基本除外のみ", False),
    ("基本除外＋トラフィック推定除外", True),
)


def _variant_table(
        records: Sequence[PaceLap],
        traffic: dict[int, dict[int, float]],
        ranks: dict[str, int],
        *,
        exclude_traffic: bool,
) -> TrendTable:
    groups: dict[tuple[int, int | None, str], list[PaceLap]] = defaultdict(list)
    for record in records:
        groups[(record.driver_number, record.stint, record.compound)].append(record)

    rows: list[TrendRow] = []
    exclusions: list[TrendExclusion] = []
    for key in sorted(
        groups,
        key=lambda item: (
            driver_sort_key(item[0], ranks),
            item[1] if item[1] is not None else 10**6,
            item[2],
        ),
    ):
        driver_number, stint, compound = key
        points: list[TrendPoint] = []
        excluded = 0
        for record in groups[key]:
            reasons = list(record.reasons)
            if exclude_traffic and record.lap_number is not None and (
                record.lap_number in traffic.get(driver_number, {})
            ):
                reasons.append("traffic")
            if not reasons and record.tyre_life is None:
                reasons.append("missing_tyre_age")
            if reasons:
                excluded += 1
                exclusions.append(TrendExclusion(
                    driver_number, record.driver_name, stint, compound,
                    record.lap_number, tuple(reasons),
                ))
                continue
            if record.lap_number is not None and record.lap_time is not None and record.tyre_life is not None:
                points.append(TrendPoint(record.lap_number, record.tyre_life, record.lap_time))
        lap_numbers = [point.lap_number for point in points]
        lap_range = (min(lap_numbers), max(lap_numbers)) if lap_numbers else None
        rows.append(TrendRow(
            driver_number, groups[key][0].driver_name, stint, compound,
            lap_range, fit_linear_trend(points), excluded,
        ))
    exclusions.sort(key=lambda item: (
        driver_sort_key(item.driver_number, ranks),
        item.stint if item.stint is not None else 10**6,
        item.compound,
        item.lap_number if item.lap_number is not None else 0,
    ))
    label = _VARIANTS[1][0] if exclude_traffic else _VARIANTS[0][0]
    return TrendTable(label, tuple(rows), tuple(exclusions))


def compute_race_trend_analysis(
        records: Sequence[PaceLap],
        traffic: dict[int, dict[int, float]],
        ranks: dict[str, int],
) -> TrendAnalysis:
    """Build both traffic settings of the race stint pace-change table."""
    return TrendAnalysis("race", tuple(
        _variant_table(records, traffic, ranks, exclude_traffic=exclude_traffic)
        for _, exclude_traffic in _VARIANTS
    ))


@tracer.start_as_current_span("race_tire_pace_trend")
def execute(session: Session, log: WarningLoggerLike, output_dir: str | Path) -> None:
    """Build the R-20 stint pace-change card, or skip when no lap times exist."""
    records = classify_laps(session.laps)
    if not any(record.lap_time is not None for record in records):
        log.info("Skipping race_tire_pace_trend: no finite lap time")
        return
    gaps_ahead = gap_observations_all(make_driver_laps_set(session.laps), ahead=True)
    analysis = compute_race_trend_analysis(records, traffic_flags(records, gaps_ahead), driver_order(session))
    figure = build_trend_figure(analysis)
    output_path = resolve_output_dir(session, output_dir) / "tire_pace_trend.png"
    save_plotly(figure, output_path, log, width=1920, height=1080)
