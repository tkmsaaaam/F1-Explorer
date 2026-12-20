"""Summarize loaded FastF1 data without requesting additional samples."""

from typing import Any

import pandas as pd
from fastf1.exceptions import DataNotLoadedError

from f1_explorer.driver_numbers import driver_number_key
from f1_explorer.scalars import positive_integer


def loaded_attribute(session: Any, name: str) -> Any:
    try:
        return getattr(session, name, None)
    except DataNotLoadedError:
        return None


def _driver_lap(row: Any) -> str:
    driver = getattr(row, "Driver", None)
    if pd.isna(driver) or not driver:
        number = driver_number_key(getattr(row, "DriverNumber", None))
        driver = "車番不明" if not number else f"車番{number}"
    lap = positive_integer(getattr(row, "LapNumber", None))
    return f"{driver} {lap}周目" if lap is not None else f"{driver} 周回不明"


def _lap_details(session: Any, details: dict[str, list[str]]) -> str:
    laps = loaded_attribute(session, "laps")
    if not isinstance(laps, pd.DataFrame) or laps.empty:
        details["欠測"].append("ラップデータ")
        return "判定不可"
    messages = loaded_attribute(session, "race_control_messages")
    has_messages = isinstance(messages, pd.DataFrame) and not messages.empty and "Message" in messages
    if has_messages:
        has_messages = any(isinstance(message, str) and message.strip() for message in messages["Message"])
    if not has_messages:
        details["欠測"].append("レースコントロールメッセージ")
    unknown = 0
    for row in laps.itertuples(index=False):
        label = _driver_lap(row)
        deleted = getattr(row, "Deleted", None)
        if pd.isna(deleted):
            unknown += 1
            if has_messages and "Deleted" in laps:
                details["欠測"].append(label + "（削除判定）")
        elif deleted:
            reason = getattr(row, "DeletedReason", None)
            details["削除ラップ"].append(label + (f"（{reason}）" if pd.notna(reason) and reason else ""))
        generated = getattr(row, "FastF1Generated", None)
        if pd.notna(generated) and generated:
            details["補正"].append(label + "（FastF1生成）")
        accurate = getattr(row, "IsAccurate", None)
        if pd.notna(accurate) and not accurate:
            details.setdefault("精度不十分", []).append(label)
        if hasattr(row, "LapTime") and pd.isna(row.LapTime):
            details["欠測"].append(label + "（ラップタイム）")
    if "Deleted" not in laps:
        details["欠測"].append("削除ラップ判定")
    if not has_messages or unknown == len(laps):
        return "判定不可"
    count = len(details["削除ラップ"])
    return f"{count} 周（未判定 {unknown} 周）" if unknown else f"{count} 周"


def collect_quality(session: Any) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return Japanese summary fields and traceable issue details."""
    details: dict[str, list[str]] = {"欠測": [], "削除ラップ": [], "補正": []}
    summary = {"削除ラップ": _lap_details(session, details)}
    drivers = loaded_attribute(session, "drivers")
    expected = {key for number in drivers if (key := driver_number_key(number))} if drivers is not None else set()
    for attr, label in (("car_data", "テレメトリ"), ("pos_data", "位置情報")):
        data = loaded_attribute(session, attr)
        if isinstance(data, dict):
            available = set()
            reported = set()
            for number, samples in data.items():
                key = driver_number_key(number)
                if key:
                    reported.add(key)
                    if samples is not None and len(samples):
                        available.add(key)
            missing = (expected | reported) - available
            summary[label] = f"{len(available)} 台" if available else "取得なし"
            details["欠測"].extend(f"{label} 車番{number}" for number in sorted(missing))
            if not reported and not expected:
                details["欠測"].append(label)
        else:
            summary[label] = "取得不可"
            details["欠測"].append(label)

    weather = loaded_attribute(session, "weather_data")
    count = int(weather["Time"].notna().sum()) if isinstance(weather, pd.DataFrame) and "Time" in weather else 0
    if count:
        summary["天候"] = f"観測 {count} 件"
    else:
        summary["天候"] = "観測時刻なし" if isinstance(weather, pd.DataFrame) else "取得不可"
        details["欠測"].append("天候")
    return summary, details
