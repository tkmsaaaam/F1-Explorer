"""Season-report tables and chart for the teammate comparison."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from re import fullmatch

import plotly.graph_objects as go

from f1_explorer.visualizations.teammate import (
    COMPARED_CODES, MAX_TYRE_LIFE_DIFFERENCE, MIN_PACE_LAPS, QUALIFYING_CODES,
    DriverRecord, HeadToHead, PairSession, SessionRecord, TeammatePair, summarize,
)

_MISSING = "—"
_CODE_LABELS = {"Q": "予選", "SQ": "スプリント予選", "R": "決勝", "S": "スプリント"}
_GAP_SYMBOLS = {"Q": "circle", "SQ": "circle-open"}
_OUTCOME_LABELS = {
    "finished": "完走", "retired": "リタイア", "did_not_start": "不出走",
    "disqualified": "失格", "not_classified": "規定周回不足", "unknown": "不明",
}
_REASON_LABELS = {
    "result_missing": "片方の結果なし（欠場または欠測）",
    "more_than_two_cars": "同じチームに3台以上",
    "session_times_missing": "全車の区分タイム欠測",
    "no_common_segment": "両者のタイムがそろう区分なし",
    "position_missing": "順位欠測",
    "retired": "リタイアあり", "did_not_start": "不出走あり",
    "disqualified": "失格あり", "not_classified": "規定周回不足あり", "unknown": "完走状況不明",
}
_PACE_REASON_LABELS = {
    "few_common_laps": f"同条件の周が{MIN_PACE_LAPS}周未満",
    "no_usable_laps": "使用できる周なし",
}


def _signed(value: float | None, unit: str) -> str:
    return _MISSING if value is None else f"{value:+.3f}{unit}"


def _segment(code: str, segment: str | None) -> str:
    """Name sprint qualifying segments SQ1-SQ3; results store them as Q1-Q3."""
    return _MISSING if segment is None else f"S{segment}" if code == "SQ" else segment


def _lap_time(value: float | None) -> str:
    if value is None:
        return _MISSING
    minutes, milliseconds = divmod(round(value * 1000), 60_000)
    return f"{minutes}:{milliseconds / 1000:06.3f}"


def _color(pair: TeammatePair) -> str:
    color = (pair.team_color or "").lstrip("#")
    return f"#{color}" if fullmatch(r"[0-9a-fA-F]{6}", color) else "#808080"


def _names(pair: TeammatePair) -> tuple[str, str]:
    return pair.driver_a, pair.driver_b or "相手不明"


def _pair_label(pair: TeammatePair) -> str:
    return f"{pair.team_name}: {' – '.join(_names(pair))}"


def _table(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Build a table from already escaped cells; the first one is the row header."""
    head = "".join(f"<th>{heading}</th>" for heading in headings)
    body = "".join(f"<tr><th>{row[0]}</th>" + "".join(f"<td>{cell}</td>" for cell in row[1:]) + "</tr>"
                   for row in rows)
    return f"<div class='table-scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def _record(total: HeadToHead) -> str:
    if not total.compared:
        return _MISSING
    ties = f"（同タイム{total.ties}）" if total.ties else ""
    return f"{total.wins_a}–{total.wins_b}{ties}"


def _reasons(total: HeadToHead) -> str:
    return "<br>".join(f"{_REASON_LABELS[reason]} {count}" for reason, count in total.reasons) or _MISSING


def _count(total: HeadToHead) -> str:
    return f"{total.compared} / {total.sessions}{'†' if total.provisional else ''}"


def _summary_table(pairs: Sequence[TeammatePair], code: str) -> str:
    qualifying = code in QUALIFYING_CODES
    rows = []
    for pair in pairs:
        total = summarize(pair, code)
        if total is None:
            continue
        row = [escape(pair.team_name), escape(" – ".join(_names(pair))), _record(total), _count(total)]
        if qualifying:
            row += [_signed(total.median_gap_seconds, " s"), _signed(total.median_gap_percent, "%"),
                    " / ".join(f"{_segment(code, name)}: {count}" for name, count in total.segments) or _MISSING]
        else:
            points = (_MISSING if total.points_a is None or total.points_b is None
                      else f"{total.points_a:g}–{total.points_b:g}（{total.points_sessions}）")
            row += [points, _signed(total.median_pace_seconds, " s"),
                    _signed(total.median_pace_percent, "%"), str(total.pace_sessions)]
        rows.append(row + [_reasons(total)])
    if not rows:
        return ""
    headings = ["チーム", "A – B", "勝敗 A–B", "比較数 / 対象数"]
    headings += (["タイム差中央値", "タイム差中央値 [%]", "比較した区分"] if qualifying else
                 ["ポイント A–B（対象数）", "同条件ペース差中央値", "同条件ペース差中央値 [%]", "ペース比較数"])
    return f"<h3>{_CODE_LABELS[code]}</h3>" + _table(headings + ["勝敗の対象外"], rows)


def _driver_result(driver: DriverRecord | None, item: PairSession) -> str:
    if driver is None:
        return "結果なし"
    if item.code in QUALIFYING_CODES:
        # A missing time does not say whether the driver took part in the segment.
        return " / ".join(_lap_time(time) for time in driver.segments)
    label = _OUTCOME_LABELS[driver.outcome]
    if driver.position is not None:
        label = f"P{driver.position} {label}"
    if driver.outcome in {"retired", "unknown"} and driver.status not in {"", "Retired"}:
        label += f"（{escape(driver.status)}）"
    return label + (f"・{driver.points:g}点" if driver.points is not None else "")


def _pace_text(item: PairSession) -> str:
    if item.pace is None:
        return _MISSING
    if item.pace.reason is not None:
        return f"{_PACE_REASON_LABELS[item.pace.reason]}（{len(item.pace.laps)}周）"
    return (f"{_signed(item.pace.median_seconds, ' s')} / {_signed(item.pace.median_percent, '%')}"
            f"<details><summary>{len(item.pace.laps)}周</summary>"
            f"{', '.join(map(str, item.pace.laps))}</details>")


def _detail_table(pair: TeammatePair) -> str:
    rows = []
    items = sorted(pair.sessions, key=lambda item: (item.round_number, COMPARED_CODES.index(item.code)))
    for item in items:
        if item.reason is not None:
            verdict = f"対象外: {_REASON_LABELS[item.reason]}"
        elif item.winner == "tie":
            verdict = "同タイム"
        else:
            verdict = escape(_names(pair)[0 if item.winner == "a" else 1])
        gap = _MISSING if item.segment is None else (
            f"{_segment(item.code, item.segment)}: {_signed(item.gap_seconds, ' s')} / {_signed(item.gap_percent, '%')}")
        rows.append((
            f"R{item.round_number} {escape(item.event)}",
            _CODE_LABELS[item.code] + ("†" if item.provisional else ""),
            _driver_result(item.a, item), _driver_result(item.b, item), verdict, gap, _pace_text(item)))
    name_a, name_b = map(escape, _names(pair))
    return _table(("大会", "セッション", f"A: {name_a}", f"B: {name_b}", "上位", "予選タイム差", "同条件ペース差"), rows)


def build_gap_figure(pairs: Sequence[TeammatePair]) -> go.Figure | None:
    """Plot every qualifying gap by pair with the qualifying median."""
    figure = go.Figure()
    labels: list[str] = []
    medians: list[tuple[float, str, int]] = []
    for pair in pairs:
        label = escape(_pair_label(pair))
        used = False
        for code, symbol in _GAP_SYMBOLS.items():
            items = [item for item in pair.sessions if item.code == code and item.gap_percent is not None]
            if not items:
                continue
            used = True
            figure.add_trace(go.Scatter(
                x=[item.gap_percent for item in items], y=[label] * len(items), mode="markers",
                name=_CODE_LABELS[code], showlegend=False,
                marker={"size": 8, "symbol": symbol, "color": _color(pair), "opacity": 0.75,
                        "line": {"width": 1, "color": "#444" if code == "Q" else _color(pair)}},
                text=[f"R{item.round_number} {escape(item.event)} {_segment(code, item.segment)}<br>"
                      f"{_signed(item.gap_seconds, ' s')} / {_signed(item.gap_percent, '%')}" for item in items],
                hovertemplate="%{y}<br>%{text}<extra></extra>"))
        if used:
            labels.append(label)
            total = summarize(pair, "Q")
            if total is not None and total.median_gap_percent is not None:
                medians.append((total.median_gap_percent, label, total.compared))
    if not labels:
        return None
    # Legend entries use neutral markers because marker color identifies the team.
    for code, symbol in _GAP_SYMBOLS.items():
        figure.add_trace(go.Scatter(x=[None], y=[labels[0]], mode="markers", name=_CODE_LABELS[code],
                                    marker={"size": 8, "symbol": symbol, "color": "#666"}))
    if medians:
        figure.add_trace(go.Scatter(
            x=[item[0] for item in medians], y=[item[1] for item in medians], mode="markers",
            name="予選の中央値", text=[f"{item[0]:+.3f}%（{item[2]}戦）" for item in medians],
            marker={"size": 20, "symbol": "line-ns", "line": {"width": 3, "color": "#111"}},
            hovertemplate="%{y}<br>中央値 %{text}<extra></extra>"))
    figure.add_vline(x=0, line={"color": "#888", "width": 1})
    figure.update_layout(
        title="チームメイトの予選タイム差（最後の共通区分）", template="plotly_white",
        height=max(420, 34 * len(labels) + 170),
        xaxis={"title": "B − A [%]（正の値はAが速い）", "ticksuffix": "%"},
        yaxis={"categoryorder": "array", "categoryarray": labels, "autorange": "reversed", "automargin": True},
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 1, "xanchor": "right"},
        margin={"l": 50, "r": 20, "t": 90, "b": 50})
    return figure


def render_teammate_section(sessions: Sequence[SessionRecord], pairs: Sequence[TeammatePair],
                            chart_html: str = "") -> str:
    """Render the self-contained teammate section, or nothing without sessions."""
    if not sessions:
        return ""
    failed = [f"R{item.round_number} {escape(item.event)} {_CODE_LABELS[item.code]}"
              for item in sessions if item.failed]
    notes = (
        "<p>AとBは各表の「A – B」の並び順です。差はB − Aで、正の値はAが速いことを示します。"
        "予選は両者がタイムを記録した最後の区分、決勝は両者がフィニッシュした大会の順位で勝敗を数えます。"
        f"同条件ペースは、同じ実ラップ・同じコンパウンド・タイヤ使用周回数の差が{MAX_TYRE_LIFE_DIFFERENCE}周以内の"
        f"通常走行を比べ、{MIN_PACE_LAPS}周以上ある大会だけを集計します。リタイアした大会も、それまでの周を使います。"
        "トラフィック、車両の損傷、チームの指示、車両仕様の違いは補正していません。†は暫定値を含みます。</p>")
    if failed:
        notes += (f"<details><summary>結果を取得できず集計していないセッション（{len(failed)}）</summary>"
                  f"{'、'.join(failed)}</details>")
    if not pairs:
        return f"<section id='season-teammates'><h2>チームメイト比較</h2>{notes}<p>比較対象がありません。</p></section>"
    summaries = "".join(_summary_table(pairs, code) for code in COMPARED_CODES)
    options = "".join(f"<option value='{index}'>{escape(_pair_label(pair))}</option>"
                      for index, pair in enumerate(pairs))
    details = "".join(f"<div class='teammate-pair' data-pair='{index}'{' hidden' if index else ''}>"
                      f"{_detail_table(pair)}</div>" for index, pair in enumerate(pairs))
    script = ("<script>document.getElementById('teammate-pair')?.addEventListener('change',e=>{"
              "document.querySelectorAll('.teammate-pair').forEach(x=>x.hidden=x.dataset.pair!==e.target.value)});"
              "</script>")
    return (f"<section id='season-teammates'><h2>チームメイト比較</h2>{notes}{chart_html}{summaries}"
            "<h3>大会別の内訳</h3><p>予選の欄はQ1 / Q2 / Q3（スプリント予選はSQ1 / SQ2 / SQ3）のタイムです。</p>"
            f"<label>組み合わせを選択 <select id='teammate-pair'>{options}</select></label>{details}{script}</section>")
