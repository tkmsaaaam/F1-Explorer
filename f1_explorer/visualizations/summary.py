"""Compact key-metric summary for a freshly loaded session report."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from math import isfinite
import re
from typing import Any

import pandas as pd

from f1_explorer.driver_numbers import driver_number_key
from f1_explorer.session_quality import loaded_attribute


_NUMERIC_TEXT = re.compile(r"[+-]?\d+(?:\.\d+)?")
_SECTOR_COLUMNS = (("Sector1Time", "S1最速"), ("Sector2Time", "S2最速"), ("Sector3Time", "S3最速"))


@dataclass(frozen=True)
class _TimedLap:
    seconds: float
    number: str
    label: str
    lap_number: str
    sectors: tuple[float | None, ...]


def _positive_seconds(value: Any) -> float | None:
    """Return a finite positive duration in seconds, or None when unavailable."""

    if value is None or pd.isna(value):
        return None
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            seconds = float(value)
        elif isinstance(value, str) and _NUMERIC_TEXT.fullmatch(value.strip()):
            seconds = float(value)
        else:
            seconds = float(pd.to_timedelta(value, errors="coerce").total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None
    return seconds if isfinite(seconds) and seconds > 0 else None


def _driver_label(code: Any, number: str | None) -> str:
    code = "" if code is None or pd.isna(code) else str(code).strip()
    if number and code and code != number:
        return f"{code}（#{number}）"
    return code or (f"#{number}" if number else "車番不明")


def _format_seconds(seconds: float) -> str:
    minutes, remainder = divmod(seconds, 60)
    return f"{int(minutes)}:{remainder:06.3f}" if minutes else f"{remainder:.3f}s"


def key_metrics(session: Any) -> dict[str, str]:
    """Derive a small, traceable set of headline metrics from loaded data.

    Missing or invalid values are omitted rather than shown as zero. Deleted
    laps never contribute to fastest times; laps with an unknown deletion flag
    are counted separately so the reported total remains explicit.
    """

    laps = loaded_attribute(session, "laps")
    if not isinstance(laps, pd.DataFrame) or laps.empty:
        return {}

    columns = set(laps.columns)
    rows = laps.to_dict("records")
    total = len(rows)
    unknown_deleted = 0
    valid: list[_TimedLap] = []
    drivers: set[str] = set()
    pit_stops = 0

    for row in rows:
        number = driver_number_key(row.get("DriverNumber"))
        if number:
            drivers.add(number)
        if "Deleted" in columns:
            deleted = row.get("Deleted")
            if deleted is None or deleted == "" or pd.isna(deleted):
                unknown_deleted += 1
                continue
            if bool(deleted):
                continue
        if "PitInTime" in columns and row.get("PitInTime") is not None and not pd.isna(row["PitInTime"]):
            pit_stops += 1
        seconds = _positive_seconds(row.get("LapTime"))
        if seconds is not None:
            lap_number = row.get("LapNumber")
            try:
                lap_text = "" if lap_number is None or pd.isna(lap_number) else f"（{int(lap_number)}周目）"
            except (TypeError, ValueError):
                lap_text = ""
            sectors = tuple(_positive_seconds(row.get(column)) for column, _ in _SECTOR_COLUMNS)
            valid.append(_TimedLap(seconds, number or "", _driver_label(row.get("Driver"), number), lap_text, sectors))

    metrics: dict[str, str] = {}
    if valid:
        fastest = min(valid, key=lambda item: (item.seconds, item.number))
        metrics["最速ラップ"] = f"{fastest.label} {_format_seconds(fastest.seconds)}{fastest.lap_number}"

    results = loaded_attribute(session, "results")
    if isinstance(results, pd.DataFrame) and not results.empty and {"Position", "DriverNumber"} <= set(results.columns):
        positions = pd.to_numeric(results["Position"], errors="coerce")
        winner = results.loc[positions == 1].to_dict("records")
        if winner:
            # Results name the driver code "Abbreviation"; laps name it "Driver".
            metrics["1位"] = _driver_label(winner[0].get("Abbreviation"),
                                           driver_number_key(winner[0].get("DriverNumber")))

    timed = f"{len(valid)} / {total} 周"
    if unknown_deleted:
        timed += f"（削除未判定 {unknown_deleted} 周）"
    metrics["タイム記録"] = timed
    if drivers:
        metrics["走行台数"] = f"{len(drivers)} 台"
    if pit_stops:
        metrics["ピットイン"] = f"{pit_stops} 回"
    for index, (column, label) in enumerate(_SECTOR_COLUMNS):
        if column not in columns:
            continue
        candidates = [(lap.sectors[index], lap.number, lap.label) for lap in valid
                      if lap.sectors[index] is not None]
        if candidates:
            seconds, _, driver = min(candidates, key=lambda item: (item[0], item[1]))
            metrics[label] = f"{driver} {_format_seconds(seconds)}"
    return metrics


def render_summary(session: Any) -> str:
    """Render headline metrics as an aside, or an empty string without data."""

    metrics = key_metrics(session)
    if not metrics:
        return ""
    fields = "".join(
        f"<div><dt>{escape(key)}</dt><dd>{escape(value)}</dd></div>"
        for key, value in metrics.items()
    )
    return (
        '<aside class="metrics" id="key-metrics" lang="ja" aria-label="主要指標">'
        '<h2>主要指標</h2><dl>' + fields + '</dl></aside>'
    )
