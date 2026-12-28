"""Declarative ordering and numbering for session reports."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path
import re
from typing import TypeVar

from f1_explorer.sessions import SessionCategory, session_definition


_Card = TypeVar("_Card")
_COMPOUND_BRANCHES = {name: branch for branch, name in enumerate(
    ("soft", "medium", "hard", "intermediate", "wet"), start=1
)}
_RESERVED_PRACTICE_KEYS = {"speed distance", "throttle", "brake", "shift on track"}

# Special slots whose source is a path convention rather than a plain PNG name.
LONG_RUN_KEY = "long run"
WEEKEND_TYRES_KEY = "weekend tyres"
SESSION_TYRES_KEY = "session tyres"


@dataclass(frozen=True, slots=True)
class LayoutItem:
    key: str
    title: str


@dataclass(frozen=True, slots=True)
class LayoutSection:
    anchor: str
    title: str
    items: tuple[LayoutItem, ...]


def _items(*values: tuple[str, str]) -> tuple[LayoutItem, ...]:
    return tuple(LayoutItem(*value) for value in values)


QUALIFYING_SECTIONS = (
    LayoutSection("results", "1. 結果の比較", _items(
        ("laptime", "予選区分別のベストラップ・セクタータイム比較"),
        ("speedfl", "ラップ条件・計測地点別の最高速度比較"),
    )),
    LayoutSection("run-history", "2. 走行履歴", _items(
        ("lap number by timing", "時刻別の走行ラップ履歴"),
        ("laptime table", "予選区分別のラップタイム一覧"),
        ("laptime by timing", "時刻別のラップタイム推移"),
        ("laptime by lap number", "ラップ番号別のラップタイム推移"),
    )),
    LayoutSection("best-lap", "3. 自己最速ラップの特徴", _items(
        ("speed and laptime", "自己最速ラップの最高速度とラップタイム"),
        ("tyre age and laptime", "自己最速ラップのタイヤ使用周回数とラップタイム"),
        ("flat out", "自己最速ラップの全開率"),
        ("ideal best", "ベストラップタイムと理論ベストタイム"),
        ("ideal best diff", "ベストラップタイムと理論ベストタイムの差"),
    )),
    LayoutSection("telemetry-comparison", "4. テレメトリー比較", _items(
        ("time distance delta", "自己最速ラップのテレメトリー比較"),
        ("speed on track", "自己最速ラップのコース上分布"),
    )),
    LayoutSection("segment-analysis", "5. 区間別分析", _items(
        ("mini segments", "ミニセグメントの配置"),
        ("mini segments durations", "ミニセグメント別の通過時間"),
        ("mini segments ranks", "ミニセグメント別の順位"),
        ("mini segments gaps to best", "ミニセグメント別の基準ラップとのタイム差"),
        ("corners", "コーナーの配置"),
        ("corners durations", "コーナー間の通過時間"),
        ("corners ranks", "コーナー間の順位"),
        ("corners gaps to best", "コーナー間の基準ラップとのタイム差"),
    )),
    LayoutSection("tyres-weather", "6. タイヤ・気象", _items(
        (WEEKEND_TYRES_KEY, "新品タイヤの投入履歴とセット数"),
        ("air temp", "気温の推移"),
        ("rainfall", "降雨の有無の推移"),
        ("track temp", "路面温度の推移"),
        ("wind speed", "風速の推移"),
    )),
    LayoutSection("attack-execution", "7. アタックの完成度", _items(
        ("attack execution", "予選区分別のアタック完成度と突破ラインとの差"),
    )),
)


PRACTICE_SECTIONS = (
    LayoutSection("results", "1. 結果の比較", _items(
        ("laptime", "セッション全体のベストタイム比較"),
        ("speedfl", "計測地点別の最高速度比較"),
    )),
    LayoutSection("run-history", "2. 走行履歴", _items(
        ("lap number by timing", "時刻別の走行ラップ履歴"),
        ("laptime table", "ラップタイム一覧"),
        ("laptime by timing", "時刻別のラップタイム推移"),
        ("laptime by lap number", "ラップ番号別のラップタイム推移"),
    )),
    LayoutSection("long-run-analysis", "3. ロングラン分析", _items(
        (LONG_RUN_KEY, "コンパウンド別のタイヤ使用周回数とラップタイム"),
    )),
    LayoutSection("best-lap", "4. 自己最速ラップの特徴", _items(
        ("speed and laptime", "自己最速ラップの最高速度とラップタイム"),
        ("tyre age and laptime", "自己最速ラップのタイヤ使用周回数とラップタイム"),
        ("flat out", "自己最速ラップの全開率"),
        ("ideal best", "ベストラップタイムと理論ベストタイム"),
        ("ideal best diff", "ベストラップタイムと理論ベストタイムの差"),
    )),
    LayoutSection("telemetry-comparison", "5. テレメトリー比較", _items(
        ("time distance delta", "自己最速ラップのテレメトリー比較"),
        ("speed distance", "自己最速ラップの速度推移"),
        ("throttle", "自己最速ラップのスロットル開度"),
        ("brake", "自己最速ラップのブレーキ操作"),
        ("speed on track", "自己最速ラップのコース上の速度分布"),
        ("shift on track", "自己最速ラップの使用ギア"),
    )),
    LayoutSection("segment-analysis", "6. 区間別分析", _items(
        ("mini segments", "ミニセグメントの配置"),
        ("mini segments durations", "ミニセグメント別の通過時間"),
        ("mini segments ranks", "ミニセグメント別の順位"),
        ("mini segments gaps to best", "ミニセグメント別の基準ラップとのタイム差"),
        ("corners", "コーナーの配置"),
        ("corners durations", "コーナー間の通過時間"),
        ("corners ranks", "コーナー間の順位"),
        ("corners gaps to best", "コーナー間の基準ラップとのタイム差"),
    )),
    LayoutSection("tyres-weather", "7. タイヤ・気象", _items(
        (WEEKEND_TYRES_KEY, "新品タイヤの投入履歴とセット数"),
        ("air temp", "気温の推移"),
        ("rainfall", "降雨の有無の推移"),
        ("track temp", "路面温度の推移"),
        ("wind speed", "風速の推移"),
    )),
    LayoutSection("tire-pace-trend", "8. タイヤ使用に伴うペース変化", _items(
        ("tire pace trend", "スティント別のタイヤ使用に伴うペース変化"),
    )),
)


RACE_SECTIONS = (
    LayoutSection("race-overview", "1. レース概要", _items(
        ("position", "周回ごとの順位推移"),
        ("laptime by lap number", "周回別のインタラクティブなラップタイム推移"),
    )),
    LayoutSection("gap-analysis", "2. ギャップ分析", _items(
        ("gap top graph", "同ラップ首位通過との差の推移"),
        ("gap top table", "同ラップ首位通過との差の一覧"),
        ("gap ahead graph", "同ラップ前順位通過との差の推移"),
        ("gap ahead table", "同ラップ前順位通過との差の一覧"),
    )),
    LayoutSection("lap-pit-analysis", "3. ラップ・ピット分析", _items(
        ("laptime graph", "周回別の静的なラップタイム推移"),
        ("laptime table", "ラップタイム一覧"),
        ("pittime table", "ピット所要時間一覧"),
    )),
    LayoutSection("start-analysis", "4. スタート分析", _items(
        ("speed first 10s", "スタート後10秒間の速度推移"),
        ("speed until turn1", "スタートから第1コーナーまでの速度推移"),
    )),
    LayoutSection("tyres", "5. タイヤ", _items(
        (SESSION_TYRES_KEY, "レース中のタイヤ使用履歴"),
        (WEEKEND_TYRES_KEY, "週末全体の新品タイヤ投入履歴"),
    )),
    LayoutSection("weather", "6. 気象", _items(
        ("air temp", "気温の推移"),
        ("rainfall", "降雨の有無の推移"),
        ("track temp", "路面温度の推移"),
        ("wind speed", "風速の推移"),
    )),
    LayoutSection("race-pace", "7. レースペース", _items(
        ("race pace", "車両・スティント・コンパウンド別のレースペース比較"),
    )),
    LayoutSection("pair-gap", "8. 2台間のギャップとイベント", _items(
        ("pair gap", "任意の2台間のギャップとイベント"),
    )),
    LayoutSection("tire-pace-trend", "9. タイヤ使用に伴うペース変化", _items(
        ("tire pace trend", "スティント別のタイヤ使用に伴うペース変化"),
    )),
    LayoutSection("undercut-overcut", "10. アンダーカット・オーバーカットの検証", _items(
        ("undercut overcut", "ピット停止前後の相対差と区間の内訳"),
    )),
)


def layout_for_session(session_name: str) -> tuple[str, tuple[LayoutSection, ...]] | None:
    definition = session_definition(session_name)
    if definition is None:
        return None
    return {
        SessionCategory.Qualifying: ("Q", QUALIFYING_SECTIONS),
        SessionCategory.FreePractice: ("P", PRACTICE_SECTIONS),
        SessionCategory.Race: ("R", RACE_SECTIONS),
    }[definition.category]


def _plain_title(title: str) -> str:
    plain = re.sub(r"^\[[QPR]-\d+(?:\.\d+)?\]\s*", "", title).strip().lower()
    return re.split(r"\s+—\s+", plain, maxsplit=1)[0]


def spec_output_key(prefix: str, sections: tuple[LayoutSection, ...], relative_path: Path) -> str | None:
    """Identify the declared card from its path within the session output."""
    if relative_path.suffix.lower() != ".png":
        return None
    if relative_path.parent == Path("long_runs"):
        if prefix == "P" and relative_path.stem.lower() in _COMPOUND_BRANCHES:
            return LONG_RUN_KEY
        return None
    if relative_path.parent == Path(".."):
        return WEEKEND_TYRES_KEY if relative_path.name == "tyres.png" else None
    if relative_path.parent != Path("."):
        return None
    key = relative_path.stem.lower().replace("_", " ")
    if key == "tyres":
        return SESSION_TYRES_KEY if prefix == "R" else None
    # These layout keys are supplied only by the special paths above.
    if key in {LONG_RUN_KEY, WEEKEND_TYRES_KEY, SESSION_TYRES_KEY}:
        return None
    if prefix == "P" and key in _RESERVED_PRACTICE_KEYS:
        return None
    return key if any(key == item.key for section in sections for item in section.items) else None


def is_spec_output(session_name: str, relative_path: Path) -> bool:
    selected = layout_for_session(session_name)
    return selected is None or spec_output_key(*selected, relative_path) is not None


def _card_key(card: str) -> tuple[str, str]:
    article = re.search(r'<article\b[^>]*id="([^"]+)"', card, re.S)
    anchor = article[1].lower() if article else ""
    heading = re.search(r"<h3>(.*?)</h3>", card, re.S)
    title = unescape(re.sub(r"<[^>]+>", "", heading[1])).strip() if heading else ""
    plain = _plain_title(title)
    display_title = re.sub(r"^\[[QPR]-\d+(?:\.\d+)?\]\s*", "", title).strip()
    if display_title != title and " — " in display_title:
        display_title = display_title.split(" — ", 1)[1]
    if "long-runs-long-runs-" in anchor:
        compound = anchor.split("long-runs-long-runs-", 1)[1].rsplit("-", 1)[0]
        return LONG_RUN_KEY, compound
    if re.search(r"telemetry-shift-on-track-\d+-", anchor):
        return "shift on track", display_title
    if re.search(r"telemetry-speed-on-track-\d+-", anchor):
        return "speed on track", display_title
    if plain == "tyres" and "external-tyres" in anchor:
        return WEEKEND_TYRES_KEY, display_title
    if plain == "tyres":
        return SESSION_TYRES_KEY, display_title
    return plain, display_title


def _resolve_item_key(key: str, sections: tuple[LayoutSection, ...]) -> str:
    """Resolve English source filenames and localized report headings."""

    if any(key == item.key for section in sections for item in section.items):
        return key
    for section in sections:
        for item in section.items:
            if key == item.title.lower():
                return item.key
    return key


def numbered_sections(
    prefix: str, sections: tuple[LayoutSection, ...],
) -> Iterator[tuple[LayoutSection, list[tuple[int, LayoutItem]]]]:
    """Keep reserved slots in the numbering even when their figures are hidden."""
    number = 0
    for section in sections:
        visible = []
        for item in section.items:
            number += 1
            if prefix != "P" or item.key not in _RESERVED_PRACTICE_KEYS:
                visible.append((number, item))
        yield section, visible


def render_spec_sections(
    prefix: str,
    sections: tuple[LayoutSection, ...],
    groups: dict[str, list[tuple[_Card, str]]],
    render_card: Callable[[_Card, str, str], str],
) -> tuple[str, str]:
    """Render navigation and cards in specification order, including fixed gaps."""
    nav = ['<a href="#summary">概要</a>']
    rendered_sections: list[str] = []
    for section, numbered_items in numbered_sections(prefix, sections):
        section_content: list[str] = []
        links: list[str] = []
        for item_number, item in numbered_items:
            # Consume the slot so a key declared twice cannot render a card twice.
            entries = groups.pop(item.key, [])
            if item.key == LONG_RUN_KEY:
                entries = sorted(entries, key=lambda entry: _COMPOUND_BRANCHES.get(entry[1].lower(), 99))
            for branch_index, (card, raw_title) in enumerate(entries):
                compound_branch = item.key == LONG_RUN_KEY and raw_title.lower() in _COMPOUND_BRANCHES
                branch_number = _COMPOUND_BRANCHES[raw_title.lower()] if compound_branch else branch_index + 1
                number = f"{item_number:02d}" + (
                    f".{branch_number}" if compound_branch or len(entries) > 1 else ""
                )
                suffix = ""
                if compound_branch:
                    suffix = f" — {raw_title.title()}"
                elif len(entries) > 1:
                    suffix = f" — {raw_title}" if raw_title and raw_title != item.key else ""
                heading = f"[{prefix}-{number}] {item.title}{suffix}"
                anchor = f"{prefix.lower()}-{number.replace('.', '-')}"
                section_content.append(render_card(card, heading, anchor))
                links.append(f'<a href="#{anchor}">{escape(heading)}</a>')
        if section_content:
            nav.append(f'<a href="#{section.anchor}">{escape(section.title)}</a>')
            rendered_sections.append(
                f'<section class="report-section" id="{section.anchor}"><h2>{escape(section.title)}</h2>'
                '<details class="figure-index"><summary>グラフ一覧</summary><ul>'
                + ''.join(f'<li>{link}</li>' for link in links)
                + '</ul></details>' + ''.join(section_content) + '</section>'
            )

    return "".join(nav), "".join(rendered_sections)


def card_heading_html(heading: str, spec_anchor: str | None = None) -> str:
    title = f"<h3>{escape(heading)}</h3>"
    if spec_anchor is None:
        return title
    return f'<span id="{spec_anchor}" style="display:block;scroll-margin-top:7rem"></span>{title}'


def _renumber_legacy_card(card: str, heading: str, anchor: str) -> str:
    card = re.sub(r'<span id="[qpr]-\d+(?:-\d+)?"[^>]*></span>', '', card, flags=re.I)
    return re.sub(
        r"<h3>.*?</h3>",
        lambda _: card_heading_html(heading, anchor),
        card, count=1, flags=re.S,
    )


def organize_session_report_html(html: str, session_name: str) -> str:
    """Reorder a report and rebuild its navigation for the session type."""
    selected = layout_for_session(session_name)
    if selected is None:
        return html
    prefix, sections = selected
    main = re.search(r"<main>(.*?)</main>", html, re.S)
    if main is None:
        return html
    cards = re.findall(r"<article\b[^>]*>.*?</article>", main[1], re.S)
    groups: dict[str, list[tuple[str, str]]] = {}
    for card in cards:
        key, raw_title = _card_key(card)
        key = _resolve_item_key(key, sections)
        groups.setdefault(key, []).append((card, raw_title))

    nav, body = render_spec_sections(prefix, sections, groups, _renumber_legacy_card)
    html = html[:main.start(1)] + body + html[main.end(1):]
    return re.sub(r'<nav>.*?</nav>', lambda _: f'<nav>{nav}</nav>', html, count=1, flags=re.S)
