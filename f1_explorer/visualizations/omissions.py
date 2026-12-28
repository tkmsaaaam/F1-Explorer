"""Explain missing numbered cards using the same layout as the report."""

from typing import Any

import pandas as pd

from f1_explorer.session_quality import loaded_attribute
from f1_explorer.visualizations.race_metrics import has_timed_pair
from f1_explorer.visualizations.report_layout import (
    LONG_RUN_KEY, WEEKEND_TYRES_KEY, layout_for_session, numbered_sections,
)

_WEATHER = {"air temp": "AirTemp", "rainfall": "Rainfall",
            "track temp": "TrackTemp", "wind speed": "WindSpeed"}


def _reason(session: Any, key: str) -> str:
    if key in _WEATHER:
        weather = loaded_attribute(session, "weather_data")
        if not isinstance(weather, pd.DataFrame) or weather.empty:
            return "天候データがない"
        if "Time" not in weather or weather["Time"].isna().all():
            return "天候の観測時刻がない"
        column = _WEATHER[key]
        if column not in weather:
            return f"天候データに {column} 列がない"
        values = weather.loc[weather["Time"].notna(), column]
        if pd.to_numeric(values, errors="coerce").isna().all():
            return f"観測時刻に対応する {column} がすべて欠測"
        if pd.isna(loaded_attribute(session, "t0_date")):
            return "観測時刻をUTCに変換する基準時刻がない"
    if key == "pair gap" and not has_timed_pair(loaded_attribute(session, "laps")):
        return "有効な通過時刻がない"
    if key == "undercut overcut":
        return "比較可能な2台のピットストップがない"
    if key in {"laptime by timing", "laptime by lap number", "laptime graph",
               "race pace", "tire pace trend"}:
        laps = loaded_attribute(session, "laps")
        if not isinstance(laps, pd.DataFrame) or "LapTime" not in laps or laps["LapTime"].isna().all():
            return "有効なラップタイムがない"
    return {
        "speed first 10s": "スタート時の有効な速度データがない",
        "speed until turn1": "コース情報または第1コーナーまでの速度データが不足",
        WEEKEND_TYRES_KEY: "週末のタイヤ情報を集計できなかった",
        "attack execution": "予選区分を取得できない、または区分別のアタック周がない",
        LONG_RUN_KEY: "表示対象のコンパウンドがない",
    }.get(key, "原因未記録")


def figure_omissions(session: Any, items: list[Any], segment_reason: str = "") -> list[str]:
    layout = layout_for_session(session.name)
    if layout is None:
        return []
    prefix, sections = layout
    present = {item.spec_key for item in items}
    omissions = []
    for section, numbered_items in numbered_sections(prefix, sections):
        for number, item in numbered_items:
            if item.key in present:
                continue
            reason = segment_reason if section.anchor == "segment-analysis" else ""
            omissions.append(f"{prefix}-{number:02d} {item.title}：{reason or _reason(session, item.key)}")
    return omissions
