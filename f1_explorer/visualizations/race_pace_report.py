"""Escaped, offline evidence for the race-pace comparison card."""

from __future__ import annotations

from html import escape
from typing import Any

REASON_LABELS = {
    "missing": "ラップ番号またはタイム欠測",
    "start": "スタート周（実ラップ1）",
    "pit": "ピットイン／アウト",
    "deleted": "削除済みラップ",
    "inaccurate": "計測精度不足",
    "red_flag": "赤旗",
    "safety_car": "SC",
    "virtual_safety_car": "VSC",
    "yellow_flag": "黄旗",
    "track_status": "通常走行以外",
    "traffic": "トラフィック推定",
}


def reason_text(reasons: list[str] | tuple[str, ...]) -> str:
    """Render reason codes with their Japanese explanations."""
    return " / ".join(f"{REASON_LABELS.get(code, code)} [{code}]" for code in reasons)


def _range_text(values: Any) -> str:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        return "なし"
    low, high = values
    return f"{low:g}〜{high:g}" if low is not None and high is not None else "なし"


def pace_details(meta: dict[str, Any]) -> str:
    """Build the collapsible exclusion and alignment notes for R-18."""
    evidence = meta.get("racePace")
    if not isinstance(evidence, dict):
        return ""
    reference = evidence.get("reference")
    reference_label = "不明"
    if isinstance(reference, dict):
        name = reference.get("name")
        number = reference.get("number")
        reference_label = f"{name}（車番 {number}）" if name and number is not None else "不明"
    threshold = evidence.get("traffic_threshold")
    threshold_text = f"{float(threshold):.3f}秒" if isinstance(threshold, (int, float)) else "1.000秒"

    parts = [
        "<details class='race-pace-details'><summary>レースペースの採否・比較条件</summary>",
        "<p>中央値・ベスト・IQR（第75百分位−第25百分位）は採用周回のラップタイムから算出し、"
        "燃料消費・路面進化・天候の補正は行いません。基準車は公式結果1位（"
        + escape(reference_label) + "）とし、同一コンパウンド・同一比較条件の中央値との差（正＝遅い）を表示します。"
        "トラフィック推定は同じ実ラップ番号の通過時刻差が" + escape(threshold_text)
        + "未満の前走車がいた場合の候補で、路上の実距離や公式ライブギャップではありません。"
        "上流の通過欠落は検出できません。採用周回数が0の統計値は「—」とし、欠測を0秒として扱いません。"
        "周回範囲は記録された最大周回数の半分以上を走行したドライバーの全スティントにわたる採用候補の重複範囲、"
        "タイヤ使用周回数の共通範囲は各コンパウンドで3周以上の採用候補があるスティント間の重複範囲です。</p>",
    ]

    windows = evidence.get("windows")
    if isinstance(windows, list) and windows:
        parts.append("<table><thead><tr><th>表示条件</th><th>コンパウンド</th>"
                     "<th>共通周回範囲 [lap]</th><th>共通タイヤ使用周回数 [laps]</th></tr></thead><tbody>")
        for row in windows:
            if not isinstance(row, dict):
                continue
            cells = (
                str(row.get("variant") or ""),
                str(row.get("compound") or "不明"),
                _range_text(row.get("lap_range")),
                _range_text(row.get("tyre_life_range")),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")

    exclusions = evidence.get("exclusions")
    if isinstance(exclusions, list) and exclusions:
        parts.append("<p>以下は基本除外（スタート・ピット・削除・精度不足・TrackStatus・欠測）と"
                     "トラフィック推定の候補周回です。整列による除外は上の共通範囲から求めます。</p>")
        parts.append("<table><thead><tr><th>車番</th><th>ドライバー</th><th>実ラップ</th>"
                     "<th>Stint</th><th>コンパウンド</th><th>理由</th><th>補足</th></tr></thead><tbody>")
        for row in exclusions:
            if not isinstance(row, dict):
                continue
            reasons = row.get("reasons")
            cells = (
                str(row.get("number") if row.get("number") is not None else "不明"),
                str(row.get("driver") or ""),
                str(row.get("lap") if row.get("lap") is not None else "欠測"),
                str(row.get("stint") if row.get("stint") is not None else "不明"),
                str(row.get("compound") or "不明"),
                reason_text(reasons if isinstance(reasons, (list, tuple)) else ()),
                str(row.get("detail") or ""),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")

    parts.append("</details>")
    return "".join(parts)
