"""Escaped, offline methodology and exclusion evidence for P-32 / R-20."""

from __future__ import annotations

from html import escape
from typing import Any

from f1_explorer.visualizations.long_run_report import REASONS as PRACTICE_REASONS
from f1_explorer.visualizations.race_pace_report import REASON_LABELS as RACE_REASON_LABELS

REASON_LABELS = {
    "missing_tyre_age": "タイヤ使用周回数が欠測",
    **PRACTICE_REASONS,
    **RACE_REASON_LABELS,
}


def reason_text(reasons: list[str] | tuple[str, ...]) -> str:
    """Render reason codes with their Japanese explanations."""
    return " / ".join(
        f"{REASON_LABELS.get(code, code)} [{code}]" for code in reasons
    )


def trend_details(meta: dict[str, Any]) -> str:
    """Build the collapsible explanation and excluded-lap table."""
    evidence = meta.get("tirePaceTrend")
    if not isinstance(evidence, dict):
        return ""
    practice = evidence.get("context") == "practice"
    parts = [
        "<details class='tire-pace-trend-details'><summary>タイヤ使用に伴うペース変化の見方・除外周</summary>",
        "<p>傾き [s/lap] は、各スティントのラップタイム [s] をタイヤ使用周回数 [laps] で"
        "最小二乗回帰した係数です。正の値は使用が進むほど遅くなる傾向、負の値は速くなる傾向を"
        "示します。95%信頼区間は回帰係数の t 分布による両側区間推定で、標本が3周以上かつ"
        "タイヤ使用周回数に異なる値がある場合だけ表示します（「—」は推定不可）。"
        "燃料消費・路面変化・トラフィックは補正しないため、純粋なタイヤ劣化量ではありません。"
        "欠測は0秒や補間で埋めません。</p>",
    ]
    if practice:
        parts.append(
            "<p>P-07のロングラン候補として採用された区間と同じ周回を用い、P-07の採否一覧の"
            "ラップ単位の除外理由を引き継ぎます。タイヤ使用周回数が欠測の周は回帰から除外します。</p>"
        )
    else:
        parts.append(
            "<p>基本除外（スタート・ピット・削除・精度不足・TrackStatus・ラップ番号／タイム欠測）"
            "に加え、タイヤ使用周回数（<code>TyreLife</code>）が欠測の周を除外します。"
            "トラフィック推定は同じ実ラップ番号の前走車との通過時刻差が1.000秒未満の周を"
            "候補とし、メニューで除外の有無を切り替えられます。路上の実距離や公式ライブギャップ"
            "ではなく、上流の通過欠落は検出できません。</p>"
        )
    exclusions = evidence.get("exclusions")
    if isinstance(exclusions, list) and exclusions:
        parts.append("<table><thead><tr><th>表示条件</th><th>車番</th><th>ドライバー</th>"
                     "<th>Stint</th><th>コンパウンド</th><th>実ラップ</th><th>理由</th>"
                     "</tr></thead><tbody>")
        for row in exclusions:
            if not isinstance(row, dict):
                continue
            reasons = row.get("reasons")
            cells = (
                str(row.get("variant") or ""),
                str(row.get("number") if row.get("number") is not None else "不明"),
                str(row.get("driver") or ""),
                str(row.get("stint") if row.get("stint") is not None else "不明"),
                str(row.get("compound") or "不明"),
                str(row.get("lap") if row.get("lap") is not None else "欠測"),
                reason_text(reasons if isinstance(reasons, (list, tuple)) else ()),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")
    parts.append("</details>")
    return "".join(parts)
