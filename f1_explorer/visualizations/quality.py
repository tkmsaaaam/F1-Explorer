"""Offline diagnostics for a freshly loaded session report."""

from contextlib import contextmanager
from datetime import datetime
from html import escape
import logging
import platform
import re
from threading import get_ident
from typing import Any, Iterator

import fastf1
import pandas as pd

from f1_explorer.analysis_state import session_final_status, session_is_finished
from f1_explorer.session_quality import collect_quality
from f1_explorer.visualizations.omissions import figure_omissions


@contextmanager
def tyre_corrections() -> Iterator[list[str] | None]:
    """FastF1 3.10 reports stint repairs only in its log, without lap numbers."""
    logger = logging.getLogger("fastf1.fastf1.core")
    if not logger.isEnabledFor(logging.WARNING):
        yield None
        return
    corrections: list[str] = []
    thread = get_ident()

    class StintHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.thread != thread:
                return
            match = re.fullmatch(r"Fixed incorrect tyre stint information for driver '([^']+)'",
                                 record.getMessage())
            if match:
                corrections.append(f"車番 {match[1]} のタイヤスティント情報（対象周は未提供）")

    handler = StintHandler(logging.WARNING)
    logger.addHandler(handler)
    try:
        yield corrections
    finally:
        logger.removeHandler(handler)


def render_quality(session: Any, items: list[Any], loaded_at: datetime,
                   separator_source: str | None, corrections: list[str] | None, segment_reason: str) -> str:
    summary, details = collect_quality(session)
    status = session_final_status(session)
    state = "確定" if session_is_finished(session) else "未確定"
    if segment_reason:
        separator_source = "unavailable"
    fields = {
        "セッション": f"{state}（{status or '状態不明'}）",
        **summary,
        "ミニセグメント境界": {
            None: "対象外",
            "unavailable": "利用不可",
            "endpoints": "始点・終点のみ",
            "saved_auto": "開催ごとの保存値",
            "estimated": "今回の自動推定",
            "configured_fallback": "旧形式の距離配列",
            "fallback_corners": "コーナー設定",
        }.get(separator_source, "不明"),
    }
    if corrections is None:
        details["欠測"].append("タイヤスティント補正の記録（FastF1 の警告ログが無効）")
    else:
        details["補正"].extend(corrections)
    details["図の省略"] = figure_omissions(session, items, segment_reason)
    metrics = "".join(f"<div><dt>{escape(key)}</dt><dd>{escape(value)}</dd></div>"
                      for key, value in fields.items())
    groups = []
    for label, entries in details.items():
        if entries:
            rows = "".join(f"<li>{escape(entry)}</li>" for entry in entries)
            note = ("<p>周回番号は FastF1 の LapNumber です。括弧内の削除理由は原文のため、"
                    "記載された周回番号と異なる場合があります。</p>" if label == "削除ラップ" else "")
            groups.append(f"<details><summary>{escape(label)}（{len(entries)}件）</summary>"
                          f"{note}<ul>{rows}</ul></details>")
    versions = f"Python {platform.python_version()} · FastF1 {fastf1.__version__} · pandas {pd.__version__}"
    return (
        '<aside class="quality" lang="ja" aria-label="データ品質">'
        '<h2>データ品質</h2>'
        f'<dl>{metrics}</dl>'
        f'<p>読込完了（キャッシュを含む） {loaded_at:%Y-%m-%d %H:%M:%S} UTC · {escape(versions)}</p>'
        f'{"".join(groups)}</aside>'
    )
