"""Per-stint pace change against tyre usage (P-32 / R-20).

Each slope is an ordinary least-squares fit of lap time [s] on tyre age
[tyre-use laps], reported with a two-sided 95% t confidence interval.  Fuel
consumption, track evolution, and traffic are not corrected, so the slope
describes a stint's observed pace change rather than pure tyre degradation.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt
from typing import Any, Sequence

import plotly.graph_objects as go

MIN_TREND_SAMPLES = 3

# Two-sided 95% Student-t critical values, indexed by degrees of freedom.
_T_CRITICAL_SMALL = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
    7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
    13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
    19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
    25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042,
}
_T_CRITICAL_LARGE = ((40, 2.021), (50, 2.009), (60, 2.000),
                     (80, 1.990), (100, 1.984), (120, 1.980))
_T_CRITICAL_LIMIT = 1.960

_HEADER = (
    "車両", "Stint", "コンパウンド", "実ラップ範囲",
    "標本数", "傾き [s/lap]", "95%信頼区間 [s/lap]", "除外周数",
)


def _t_critical(df: int) -> float:
    """Return the two-sided 95% t critical value for ``df`` degrees of freedom."""
    if df in _T_CRITICAL_SMALL:
        return _T_CRITICAL_SMALL[df]
    for (low_df, low_t), (high_df, high_t) in zip(_T_CRITICAL_LARGE, _T_CRITICAL_LARGE[1:]):
        if df <= high_df:
            fraction = (df - low_df) / (high_df - low_df)
            return low_t + (high_t - low_t) * fraction
    return _T_CRITICAL_LIMIT


@dataclass(frozen=True, slots=True)
class TrendPoint:
    """One lap used in a stint's pace-change regression."""

    lap_number: int
    tyre_age: float
    lap_time: float


@dataclass(frozen=True, slots=True)
class PaceTrend:
    """Least-squares slope and its two-sided 95% confidence interval."""

    slope: float
    ci_low: float
    ci_high: float
    samples: int


@dataclass(frozen=True, slots=True)
class TrendExclusion:
    """One excluded lap with the reason codes that caused its exclusion."""

    driver_number: int
    driver_name: str
    stint: int | None
    compound: str
    lap_number: int | None
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TrendRow:
    """One driver/stint/compound group's trend summary."""

    driver_number: int
    driver_name: str
    stint: int | None
    compound: str
    lap_range: tuple[int, int] | None
    trend: PaceTrend | None
    excluded_count: int


@dataclass(frozen=True, slots=True)
class TrendTable:
    """One selectable variant of the trend table."""

    label: str
    rows: tuple[TrendRow, ...]
    exclusions: tuple[TrendExclusion, ...]


@dataclass(frozen=True, slots=True)
class TrendAnalysis:
    """All variants backing the interactive tire-pace-trend card."""

    context: str
    tables: tuple[TrendTable, ...]


def fit_linear_trend(points: Sequence[TrendPoint]) -> PaceTrend | None:
    """Fit lap time [s] = a + b * tyre age [laps] by OLS with a 95% t-CI.

    Returns ``None`` when fewer than three finite points are available, when
    every point has the same tyre age, or when the residual variance cannot be
    estimated.  Missing values are never replaced with zero or interpolated.
    """
    samples = [
        (point.tyre_age, point.lap_time) for point in points
        if isfinite(point.tyre_age) and isfinite(point.lap_time)
    ]
    count = len(samples)
    if count < MIN_TREND_SAMPLES:
        return None
    mean_x = sum(x for x, _ in samples) / count
    mean_y = sum(y for _, y in samples) / count
    sxx = sum((x - mean_x) ** 2 for x, _ in samples)
    if not isfinite(sxx) or sxx <= 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in samples)
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    df = count - 2
    sse = sum((y - (intercept + slope * x)) ** 2 for x, y in samples)
    if not isfinite(sse) or not isfinite(slope):
        return None
    standard_error = sqrt((sse / df) / sxx)
    margin = _t_critical(df) * standard_error
    if not isfinite(margin):
        return None
    return PaceTrend(slope, slope - margin, slope + margin, count)


def _signed(value: float | None) -> str:
    if value is None or not isfinite(value):
        return "—"
    return f"{value:+.3f}"


def _table_columns(table: TrendTable) -> list[list[str]]:
    columns: list[list[str]] = [[] for _ in _HEADER]
    for row in table.rows:
        label = f"{row.driver_name} ({row.driver_number})" if row.driver_name else str(row.driver_number)
        lap_range = (
            f"{row.lap_range[0]}–{row.lap_range[1]}"
            if row.lap_range is not None else "不明"
        )
        ci = (
            f"[{_signed(row.trend.ci_low)}, {_signed(row.trend.ci_high)}]"
            if row.trend is not None else "—"
        )
        values = (
            label,
            str(row.stint) if row.stint is not None else "不明",
            row.compound,
            lap_range,
            str(row.trend.samples) if row.trend is not None else "0",
            _signed(row.trend.slope) if row.trend is not None else "—",
            ci,
            str(row.excluded_count),
        )
        for column, value in zip(columns, values):
            column.append(value)
    return columns


def _evidence_meta(analysis: TrendAnalysis) -> dict[str, Any]:
    exclusions = [
        {
            "variant": table.label,
            "number": item.driver_number,
            "driver": item.driver_name,
            "stint": item.stint,
            "compound": item.compound,
            "lap": item.lap_number,
            "reasons": list(item.reasons),
        }
        for table in analysis.tables
        for item in table.exclusions
    ]
    return {
        "f1ExplorerKind": "tirePaceTrend",
        "tirePaceTrend": {
            "context": analysis.context,
            "variants": [table.label for table in analysis.tables],
            "exclusions": exclusions,
        },
    }


def build_trend_figure(analysis: TrendAnalysis) -> go.Figure:
    """Build the offline Plotly table with optional comparison-condition menu."""
    columns = _table_columns(analysis.tables[0])
    buttons = [
        {
            "label": table.label,
            "method": "update",
            "args": [{"cells.values": _table_columns(table)}],
        }
        for table in analysis.tables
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
            "active": 0,
        }]
    figure = go.Figure(data=[go.Table(
        header=go.table.Header(
            values=list(_HEADER), fill=go.table.header.Fill(color="lightgrey"), align="center"),
        cells=go.table.Cells(values=columns, align="center"),
    )])
    figure.update_layout(**layout)
    return figure


__all__ = [
    "MIN_TREND_SAMPLES",
    "PaceTrend",
    "TrendAnalysis",
    "TrendExclusion",
    "TrendPoint",
    "TrendRow",
    "TrendTable",
    "build_trend_figure",
    "fit_linear_trend",
]
