"""Escaped, offline methodology and evidence for the undercut/overcut card (R-21)."""

from __future__ import annotations

from html import escape
from typing import Any

from f1_explorer.visualizations.race_pair_gap_report import REASON_LABELS as GAP_REASON_LABELS
from f1_explorer.visualizations.race_pace_report import REASON_LABELS as RACE_REASON_LABELS

REASON_LABELS = {
    "missing_crossing": "計測区間の通過時刻が欠測",
    "invalid_pit_timing": "ピット区間の時刻が欠測または逆転",
    "inconsistent_timing": "区間合計と通過時刻差が一致しない",
    "missing_gap": "通過時刻差が欠測",
    **RACE_REASON_LABELS,
    **GAP_REASON_LABELS,
}

FLAG_LABELS = {
    "safety_car": "SC",
    "virtual_safety_car": "VSC",
    "red_flag": "赤旗",
    "yellow_flag": "黄旗",
}


def reason_text(reason: str) -> str:
    """Render a missing-reason code with its Japanese explanation."""
    return f"{REASON_LABELS.get(reason, reason)} [{reason}]"


def _flag_label(raw: Any) -> str:
    codes = raw.split("/") if isinstance(raw, str) else list(raw or [])
    return "/".join(FLAG_LABELS.get(str(code), str(code)) for code in codes)


def undercut_details(meta: dict[str, Any]) -> str:
    """Build the collapsible explanation, flag/traffic evidence, and skipped windows."""
    evidence = meta.get("undercut")
    if not isinstance(evidence, dict):
        return ""
    parts = [
        "<details class='undercut-details'><summary>アンダーカット・オーバーカットの見方・注記</summary>",
        "<p>先にピットへ入る車をA、後に続く車をBとし、Aのピットイン周の前周からBのピットアウト周までを"
        "測定区間とします。ギャップはR-03〜06・R-19と同じ同じ実ラップ番号の通過時刻"
        "（<code>Laps.Time</code>）の差 <strong>A−B [s]</strong> で、正の値はAが後方、負の値はAが先行します。"
        "各車の区間を「旧タイヤ周回」「インラップ（開始線→ピット入口）」「ピットレーン（入口→出口）」"
        "「アウトラップ（ピット出口→次周通過）」「新タイヤ周回」に重複なく分け、"
        "両車の各区間の所要時間差を表示します。5つの差の合計は「相対変化」と一致します。"
        "負の相対変化はAが前進したアンダーカット、正の相対変化はBが前進したオーバーカットを示します。</p>",
        "<p>ピットレーン差はR-09の入口から出口までの通過時間の差であり、"
        "正味ピットロスや停止作業時間ではありません。インラップ差・アウトラップ差には"
        "ピットレーンの通過時間は含まれず、タイヤ交換の作業時間や路面位置の差は分離できません。"
        "燃料消費・路面進化・天候は補正せず、欠測は0秒や補間で埋めません。</p>",
        "<p>SC／VSC／赤旗・黄旗は <code>TrackStatus</code> の区間、渋滞はR-18と同じ"
        "同じ実ラップ番号の前走車との通過時刻差が1.000秒未満の周（通常走行のみ）を"
        "注記に集計します。路上の実距離や公式ライブギャップではなく、上流の通過欠落は検出できません。"
        "これらが相対変化に与える影響は補正しないため、判定は観測値の整理です。</p>",
    ]
    candidates = evidence.get("candidates")
    if isinstance(candidates, list) and candidates:
        parts.append("<table><thead><tr><th>車両A / B</th><th>A 停止周</th><th>B 停止周</th>"
                     "<th>実ラップ区間</th><th>SC・旗の周</th><th>渋滞の周</th><th>注記</th>"
                     "</tr></thead><tbody>")
        for row in candidates:
            if not isinstance(row, dict):
                continue
            pair = f"{row.get('nameA') or ''} ({row.get('driverA')}) / " \
                   f"{row.get('nameB') or ''} ({row.get('driverB')})"
            lap_range = row.get("lapRange")
            span = f"{lap_range[0]}–{lap_range[1]}" if isinstance(lap_range, list) and len(lap_range) == 2 else "不明"
            flags = ", ".join(
                f"{item.get('lap')}: {_flag_label(item.get('flags'))}"
                for item in (row.get("flagLaps") or []) if isinstance(item, dict)
            ) or "なし"
            traffic = ", ".join(
                str(item.get("lap")) for item in (row.get("trafficLaps") or []) if isinstance(item, dict)
            ) or "なし"
            cells = (
                pair,
                str(row.get("aStop") or "不明"),
                str(row.get("bStop") or "不明"),
                span,
                flags,
                traffic,
                str(row.get("note") or "なし"),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")

    exclusions = evidence.get("exclusions")
    if isinstance(exclusions, list) and exclusions:
        parts.append("<p>通過時刻やピット区間の時刻が不足して計測できなかった候補</p>"
                     "<table><thead><tr><th>車両A / B</th><th>A 停止周</th><th>B 停止周</th>"
                     "<th>理由</th></tr></thead><tbody>")
        for row in exclusions:
            if not isinstance(row, dict):
                continue
            pair = f"{row.get('nameA') or ''} ({row.get('driverA')}) / " \
                   f"{row.get('nameB') or ''} ({row.get('driverB')})"
            cells = (
                pair,
                str(row.get("aInLap") if row.get("aInLap") is not None else "不明"),
                str(row.get("bInLap") if row.get("bInLap") is not None else "不明"),
                reason_text(str(row.get("reason") or "missing_gap")),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")
    parts.append("</details>")
    return "".join(parts)


__all__ = ["REASON_LABELS", "reason_text", "undercut_details"]
