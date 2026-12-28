"""Escaped, offline methodology and evidence for the attack card (Q-27)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from html import escape
from typing import Any

REASON_LABELS = {
    "not_attack": "区分内の自己最速の107%を超える周",
    "deleted": "削除ラップ",
    "inaccurate": "計測精度不足",
    "no_cutline": "突破ラインのない区分、または参加台数を確認できない",
    "too_few_times": "タイムを記録した車が突破台数に満たない",
    "inconsistent_advancers": "タイム順の突破車と次区分の出走車が一致しない",
}


def reason_text(reasons: Sequence[str]) -> str:
    """Render reason codes with their Japanese explanations."""
    return " / ".join(f"{REASON_LABELS.get(code, code)} [{code}]" for code in reasons)


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in row) + "</tr>" for row in rows)
    return ("<table><thead><tr>" + "".join(f"<th>{escape(name)}</th>" for name in header)
            + f"</tr></thead><tbody>{body}</tbody></table>")


def _seconds(value: object) -> str:
    return f"{value:.3f}" if isinstance(value, (int, float)) else "—"


def _rows(evidence: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = evidence.get(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _car(row: dict[str, Any]) -> str:
    return f"{row.get('driver') or ''} ({row.get('number')})".strip()


def attack_details(meta: dict[str, Any]) -> str:
    """Build the collapsible definitions, cutlines, and excluded-lap table."""
    evidence = meta.get("qualifyingAttack")
    if not isinstance(evidence, dict):
        return ""
    parts = [
        "<details class='qualifying-attack-details'><summary>アタックの見方・突破ライン・除外周</summary>",
        "<p>アタックは、ピットイン／アウトを含まずラップタイムがある周のうち、同じ区分の自己最速"
        "（削除ラップを含む）の107%以内の周です。有効は削除されず計測精度を満たす周、削除は削除された"
        "アタックの数で、「—」は判定不可です。ラップタイムを残さず中断したアタックは数えられません。</p>",
        "<p>理論ベストは区分内のセクター自己ベストの合計です。「理論差」は区分タイム − 理論ベスト、"
        "S1〜S3損失はその区間別の内訳で、大きいほど1周にまとめ切れていません。"
        "計時周が1周だけなら差は必ず0、区分タイムが有効アタックの最速と一致しなければ「—」です。"
        "「最終改善」はそれまでの有効ベスト − 最後のアタックで、正の値は短縮、負の値は未更新、"
        "「削除」は最後のアタックの削除を示します。再現性は有効アタックのセクタータイムの中央値 − 最速で、"
        "小さいほど安定し、2周未満は「—」です。</p>",
        "<p>突破ラインは次の区分へ進む最下位の車のタイムで、「突破線差」は 自車 − 突破ラインです（正の値は届かなかった量）。"
        "順位は削除されていない周（削除情報がない車は公式結果を優先）のタイム順で、降格・失格後の公式順位とは異なる場合があります。"
        "路面変化・トウ・燃料・タイヤの差は補正しないため、差の原因は特定できません。</p>",
        _table(("区分", "突破順位", "突破ライン [s]", "該当車", "欠測理由"), (
            (row.get("segment"), row.get("rank") or "—", _seconds(row.get("seconds")), row.get("driver") or "—",
             reason_text([row["reason"]]) if row.get("reason") else "なし")
            for row in _rows(evidence, "cutlines"))),
    ]
    differences = _rows(evidence, "officialDifferences")
    if differences:
        parts.append("<p>採用した区分タイムと公式結果のタイムが異なる車</p>")
        parts.append(_table(("区分", "車両", "採用タイム [s]", "公式結果 [s]"), (
            (row.get("segment"), _car(row), _seconds(row.get("laps")), _seconds(row.get("official")))
            for row in differences)))
    exclusions = _rows(evidence, "exclusions")
    if exclusions:
        parts.append("<p>有効アタックから除外した周（ピットイン／アウト周とタイム欠測周を除く）</p>")
        parts.append(_table(("区分", "車両", "実ラップ", "タイム [s]", "理由"), (
            (row.get("segment"), _car(row), row.get("lap") if row.get("lap") is not None else "欠測",
             _seconds(row.get("seconds")), reason_text(row.get("reasons") or ()))
            for row in exclusions)))
    parts.append("</details>")
    return "".join(parts)


__all__ = ["REASON_LABELS", "attack_details", "reason_text"]
