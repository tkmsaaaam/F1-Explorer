"""Interactive result comparisons for practice reports."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from f1_explorer.visualizations.style import driver_team_colors
from f1_explorer.visualizations.chart_ranges import bar_range
from f1_explorer.visualizations.qualifying_speed import _TowContext, _measurement_values, _telemetry_cache


def _speed_range(values: list[float]) -> list[float] | None:
    if not values:
        return None
    return [max(0, min(values) - 5), max(values) + 5]


def _truthy(values):
    """Convert nullable object values without pandas' deprecated fillna downcast."""
    return values.map(lambda value: False if pd.isna(value) else bool(value))


def _valid(laps):
    if laps.empty or "IsAccurate" not in laps:
        return laps.iloc[:0]
    result = laps.loc[_truthy(laps["IsAccurate"])]
    return result.loc[~_truthy(result["Deleted"])] if "Deleted" in result else result


def _driver_laps(session):
    laps = _valid(session.laps)
    return laps.dropna(subset=["Driver"]) if "Driver" in laps else laps.iloc[:0]


def _best(laps, key):
    if laps.empty or key not in laps:
        return [], [], {}, []
    values = pd.to_timedelta(laps[key], errors="coerce").dt.total_seconds()
    valid = laps.loc[values.notna() & (values > 0)].assign(_value=values)
    if valid.empty:
        return [], [], {}, []
    best = valid.groupby("Driver")["_value"].min().sort_values()
    teams = (valid.sort_values("_value").drop_duplicates("Driver").set_index("Driver")["Team"].to_dict()
             if "Team" in valid else {})
    drivers, values = best.index.tolist(), best.tolist()
    ratios = (best / best.min() * 100).tolist()
    return drivers, values, teams, ratios


def make_practice_best(session):
    laps = _driver_laps(session)
    combinations = []
    for key, label in (("LapTime", "ラップ"), ("Sector1Time", "S1"),
                       ("Sector2Time", "S2"), ("Sector3Time", "S3")):
        drivers, values, teams, ratios = _best(laps, key)
        cells = [list(range(1, len(drivers) + 1)), drivers,
                 [f"{v:.3f}" for v in values], [f"{r:.3f}%" for r in ratios]]
        combinations.append((label, drivers, values, ratios, cells, driver_team_colors(drivers, teams, session)))
    fig = make_subplots(rows=2, cols=1, specs=[[{"type": "xy"}], [{"type": "table"}]],
                        row_heights=[0.48, 0.52], vertical_spacing=0.04)
    first = combinations[0]
    for index, (_, drivers, values, ratios, cells, colors) in enumerate(combinations[:1]):
        fig.add_trace(go.Bar(x=drivers, y=values, marker_color=colors, name="タイム", visible=True,
                             text=[f"{v:.3f} s<br>{r:.3f}%" for v, r in zip(values, ratios)],
                             textposition="inside", textangle=0, insidetextanchor="end",
                             hovertemplate="%{x}: %{y:.3f} s<extra></extra>"), row=1, col=1)
        fig.add_trace(go.Bar(x=drivers, y=ratios, marker_color=colors, name="最速比率", visible=False,
                             text=[f"{v:.3f} s<br>{r:.3f}%" for v, r in zip(values, ratios)],
                             textposition="inside", textangle=0, insidetextanchor="end",
                             hovertemplate="%{x}: %{y:.3f}%<extra></extra>"), row=1, col=1)
        fig.add_trace(go.Table(visible=True, header={"values": ["順位", "ドライバー", "タイム [s]", "最速比率 [%]"]},
                               cells={"values": cells, "height": 28}), row=2, col=1)
    buttons = []
    for label, drivers, values, ratios, cells, colors in combinations:
        buttons.append(dict(label=label, method="update", args=[
            {"x": [drivers, drivers, None], "y": [values, ratios, None],
             "marker.color": [colors, colors, None], "text": [
                 [f"{v:.3f} s<br>{r:.3f}%" for v, r in zip(values, ratios)],
                 [f"{v:.3f} s<br>{r:.3f}%" for v, r in zip(values, ratios)], None],
             "visible": [True, False, True], "cells.values": [None, None, cells]},
            {"title.text": f"{label}（Practice）", "yaxis.autorange": False,
             "yaxis.title.text": "Time [s]", "updatemenus[1].active": 0,
             "yaxis.range": bar_range(values),
             "xaxis.categoryarray": drivers}]))
    views = [dict(label="タイム", method="update", execute=False, args=[{"visible": [True, False, True]}, {"yaxis.title.text": "Time [s]"}]),
             dict(label="最速比率", method="update", execute=False, args=[{"visible": [False, True, True]}, {"yaxis.title.text": "Best time ratio [%]"}])]
    fig.update_layout(title="ラップ（Practice）", height=1500, showlegend=False, meta={"f1ExplorerKind": "practiceBest"},
                      xaxis={"title": "Driver", "categoryorder": "array", "categoryarray": first[1]},
                      yaxis={"title": "Time [s]", "tickformat": ".3f", "range": bar_range(first[2]), "autorange": False},
                      updatemenus=[{"buttons": buttons, "x": 0, "y": 1.14}, {"buttons": views, "x": .55, "y": 1.14, "direction": "right"}])
    return fig


def make_practice_speed(session):
    metrics = (("SpeedFL", "フィニッシュライン"), ("SpeedI1", "第1中間計測地点"),
               ("SpeedI2", "第2中間計測地点"), ("SpeedST", "スピードトラップ"))
    laps = _driver_laps(session)
    telemetry_cache = _telemetry_cache(laps)
    tow_context = _TowContext(laps, telemetry_cache, row_source=session.laps)
    fig = go.Figure()
    choices = []
    for key, label in metrics:
        values = pd.to_numeric(laps.get(key, pd.Series(index=laps.index, dtype=float)), errors="coerce")
        valid = laps.loc[(values > 0) & (values < float("inf"))]
        if valid.empty:
            choices.append((label, [], [], [], {}, key))
            continue
        drivers, speeds, teams, tow = _measurement_values(
            valid, key, telemetry_cache, session, tow_context=tow_context,
        )
        choices.append((label, drivers, speeds, driver_team_colors(drivers, teams, session), tow, key))
    for index, (label, drivers, values, colors, tow, key) in enumerate(choices):
        text = [f"<b>{value:.1f}</b>" if tow.get(driver, False) and key != "SpeedST" else f"{value:.1f}"
                for driver, value in zip(drivers, values)]
        fig.add_trace(go.Bar(x=drivers, y=values, name=label, visible=index == 0, marker_color=colors,
                             text=text, textposition="inside",
                             hovertemplate="%{x}: %{y:.1f} km/h<extra></extra>"))
    buttons = [dict(label=label, method="update", args=[{"visible": [i == index for i in range(4)],
                    "x": [drivers if i == index else None for i in range(4)],
                    "y": [values if i == index else None for i in range(4)]},
                    {"title.text": label + "（Practice）", "yaxis.title.text": "Speed [km/h]",
                     "yaxis.autorange": False, "yaxis.range": _speed_range(values),
                    "xaxis.categoryarray": drivers}]) for index, (label, drivers, values, _, _, _) in enumerate(choices)]
    fig.update_layout(title="フィニッシュライン（Practice）", meta={"f1ExplorerKind": "practiceSpeed"},
                      showlegend=False, xaxis={"title": "Driver"},
                      yaxis={"title": "Speed [km/h]", "range": _speed_range(choices[0][2]), "autorange": False},
                      updatemenus=[{"buttons": buttons, "x": 0, "y": 1.14}])
    return fig
