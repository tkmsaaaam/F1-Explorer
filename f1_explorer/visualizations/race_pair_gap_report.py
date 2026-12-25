"""Escaped, offline evidence for the any-two-car gap card (R-19)."""

from __future__ import annotations

from html import escape
from typing import Any

from f1_explorer.visualizations.pair_gap_spec import EVENT_STYLES, STATUS_STYLES, pair_key

EVENT_LABELS = {kind: style[0] for kind, style in EVENT_STYLES.items()}
STATUS_LABELS = {kind: style[0] for kind, style in STATUS_STYLES.items()}
REASON_LABELS = {
    "missing_own_record": "Aの通過時刻または記録がない",
    "missing_comparison": "Bの同一実ラップ記録がない",
    "missing_comparison_time": "Bの通過時刻がない",
    "invalid_time_order": "通過時刻の差が有限でない",
}


def reason_text(reason: str | None) -> str:
    """Render a gap missing-reason code with its Japanese explanation."""
    if not reason:
        return ""
    return f"{REASON_LABELS.get(reason, reason)} [{reason}]"


def pair_gap_details(meta: dict[str, Any]) -> str:
    """Build the collapsible explanation and event table for R-19."""
    evidence = meta.get("pairGap")
    if not isinstance(evidence, dict):
        return ""
    labels = evidence.get("driverLabels") or []
    initial_a, initial_b = evidence.get("initialA"), evidence.get("initialB")
    events_key = pair_key(initial_a, initial_b) if (
        isinstance(initial_a, int) and isinstance(initial_b, int)
    ) else None
    initial_pair = labels[0] if labels else "不明"
    if len(labels) >= 2:
        initial_pair = f"{labels[0]} − {labels[1]}"

    parts = [
        "<details class='pair-gap-details'><summary>2台間ギャップの見方・イベント一覧</summary>",
        "<p>上部の2つのメニューで比較する車両A・Bを選択できます。表示値は同じ実ラップ番号の"
        "通過時刻（FastF1 <code>Laps.Time</code>）の差 <strong>A−B [s]</strong> で、"
        "正の値はAが後方、負の値はAが先行したことを示します。R-03〜06と同じく路上の実距離や"
        "公式ライブギャップではなく、通過記録が欠けると上流の通過順自体が変わり得るため"
        "真の前後関係を保証しません。欠測は0秒や補間で埋めず、「欠測」マーカーのホバーに理由を表示します。"
        "周回遅れでも別々の実ラップ同士は比較しません。"
        "車両を切り替えるとY軸の表示範囲とスライダーは選択した組み合わせに合わせて更新されます。</p>",
        "<p>枠内の色付き帯はセッション共通の赤旗・SC・VSCの区間、点は"
        "ピット、タイヤ交換、ペナルティ（告知／消化）、順位逆転（連続する2周で両車の公式順位が入れ替わる周）です。"
        "タイヤ交換は連番周のコンパウンドまたはStintの変化、ペナルティはレースコントロールメッセージを"
        "対象車の通過時刻基準で最初に到達した周に対応させています。すべての事象を判定できるわけではありません。</p>",
    ]

    legend = ["<table><thead><tr><th>表示</th><th>意味</th></tr></thead><tbody>"]
    for kind, label in EVENT_LABELS.items():
        legend.append(f"<tr><td>{escape(label)}</td><td>{escape(kind)}</td></tr>")
    for kind, label in STATUS_LABELS.items():
        legend.append(f"<tr><td>{escape(label)}（帯）</td><td>{escape(kind)}</td></tr>")
    for reason, label in REASON_LABELS.items():
        legend.append(f"<tr><td>{escape(label)}</td><td>{escape(reason)}</td></tr>")
    legend.append("</tbody></table>")
    parts.extend(legend)

    spans = evidence.get("statusSpans")
    if isinstance(spans, list) and spans:
        parts.append("<p>セッション共通の赤旗・SC・VSC区間（実ラップ）</p><table><thead><tr><th>区分</th>"
                     "<th>開始周</th><th>終了周</th></tr></thead><tbody>")
        for row in spans:
            if not isinstance(row, dict):
                continue
            label = STATUS_LABELS.get(str(row.get("kind")), str(row.get("kind")))
            cells = (label, str(row.get("start")), str(row.get("end")))
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")

    events = (evidence.get("events") or {}).get(events_key or "")
    if isinstance(events, list) and events:
        parts.append(
            "<p>初期表示の組み合わせ（" + escape(initial_pair) + "）のイベント一覧です。"
            "メニューで車両を切り替えると、グラフ上の各点のホバーで詳細を確認できます。</p>"
        )
        parts.append("<table><thead><tr><th>実ラップ</th><th>区分</th><th>車両</th><th>詳細</th></tr></thead><tbody>")
        for row in events:
            if not isinstance(row, dict):
                continue
            label = EVENT_LABELS.get(str(row.get("kind")), str(row.get("kind")))
            cells = (
                str(row.get("lap") if row.get("lap") is not None else "不明"),
                label,
                str(row.get("driver") if row.get("driver") else "両車"),
                str(row.get("detail") or ""),
            )
            parts.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
        parts.append("</tbody></table>")

    parts.append("</details>")
    return "".join(parts)
