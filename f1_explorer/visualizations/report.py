"""Generate a self-contained, offline HTML report for one session.

Plotly figures are captured for interactive rendering, and static images are
embedded. Fresh reports use registered outputs. Rebuilds can include declared
PNG files.
"""

from __future__ import annotations

from f1_explorer.sessions import is_race_session

import base64
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import re
from typing import Any, Iterable

from f1_explorer.visualizations.long_run_report import selection_details
from f1_explorer.visualizations.qualifying_attack_report import attack_details
from f1_explorer.visualizations.quality import render_quality
from f1_explorer.visualizations.race_pace_report import pace_details
from f1_explorer.visualizations.race_pair_gap_report import pair_gap_details
from f1_explorer.visualizations.report_layout import (
    LONG_RUN_KEY,
    card_heading_html,
    is_spec_output,
    layout_for_session,
    render_spec_sections,
    spec_output_key,
)
from f1_explorer.visualizations.report_navigation import render_session_links
from f1_explorer.visualizations.summary import render_summary
from f1_explorer.visualizations.tire_pace_trend_report import trend_details
from f1_explorer.visualizations.undercut_report import undercut_details


_CURRENT_REPORT: ContextVar["SessionReport | None"] = ContextVar(
    "f1_explorer_current_report", default=None
)

_DETAIL_RENDERERS = {
    "longRunSelection": lambda meta: (
        selection_details(meta["longRunSelection"])
        if isinstance(meta.get("longRunSelection"), list) else ""
    ),
    "racePace": pace_details,
    "pairGap": pair_gap_details,
    "tirePaceTrend": trend_details,
    "undercut": undercut_details,
    "qualifyingAttack": attack_details,
}

_SECTION_ORDER = (
    "Summary",
    "Run Volume",
    "Short Runs",
    "Long Runs",
    "Telemetry",
    "Race",
    "Tyres",
    "Weather",
    "Static Graphs",
)

@dataclass(slots=True)
class ReportItem:
    """One graph or image displayed in the report."""

    path: Path
    title: str
    section: str
    anchor: str
    figure_json: str | None = None
    spec_key: str | None = None

    @property
    def interactive(self) -> bool:
        return self.figure_json is not None


def current_report() -> "SessionReport | None":
    """Return the report active for the current analysis context."""

    return _CURRENT_REPORT.get()


def _figure_metadata(figure_json: str) -> tuple[dict[str, Any], bool]:
    """Read layout metadata and detect table traces for the report card."""
    try:
        figure = json.loads(figure_json)
    except ValueError:
        return {}, False
    if not isinstance(figure, dict):
        return {}, False

    layout = figure.get("layout")
    meta = layout.get("meta") if isinstance(layout, dict) else None
    data = figure.get("data")
    has_table = isinstance(data, list) and any(
        isinstance(trace, dict) and trace.get("type") == "table" for trace in data
    )
    return (meta if isinstance(meta, dict) else {}), has_table


def _slug(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "figure"


def _section_for(relative_path: Path) -> str:
    parts = [part.lower() for part in relative_path.parts]
    name = relative_path.stem.lower()
    if "long_run" in name or "long_runs" in parts:
        return "Long Runs"
    if any(key in name or key in parts for key in ("telemetry", "speed_distance", "speed_on_track", "shift_on_track", "time_distance_delta", "throttle", "brake", "drs")):
        return "Telemetry"
    if any(key in name for key in ("weather", "air_temp", "track_temp", "wind_speed", "rainfall")):
        return "Weather"
    if any(key in name for key in ("lap_number", "laptime", "pit_time", "pit")):
        return "Run Volume"
    if any(key in name for key in ("tyre", "tire")):
        return "Tyres"
    if any(key in name for key in ("position", "gap", "speed_first", "speed_until", "race", "undercut", "overcut")):
        return "Race"
    if any(key in name for key in ("best", "segment", "flat_out", "ideal", "gear", "time_distance", "attack")):
        return "Short Runs"
    return "Static Graphs"


def _title_for(relative_path: Path) -> str:
    words = re.sub(r"[_-]+", " ", relative_path.stem).strip()
    return words.title() or relative_path.name


def _is_interactive_telemetry_path(relative_path: Path) -> bool:
    """Return whether a static telemetry image is replaced in the report."""

    return any(
        part.lower() in {
            "brake",
            "shift_on_track",
            "speed_distance",
            "speed_on_track",
            "throttle",
            "time_distance_delta",
        }
        for part in relative_path.parts[:-1]
    )


_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "templates" / "template.html"


def _report_runtime_js() -> str:
    """Concatenate the browser runtime modules in declaration order."""

    directory = _TEMPLATE_PATH.parent / "report_runtime"
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(directory.glob("*.js")))


def _render_template(**values: str) -> str:
    html = _TEMPLATE_PATH.read_text(encoding="utf-8")
    if "@@REPORT_JS@@" in html:
        values.setdefault("report_js", _report_runtime_js())
    # One pass keeps markers embedded in event names or figure JSON literal;
    # unknown markers stay literal instead of failing report generation.
    return re.sub(
        r"@@([A-Z_]+)@@",
        lambda marker: values.get(marker[1].lower(), marker[0]),
        html,
    )


def _render_card(item: ReportItem, heading: str, spec_anchor: str | None = None) -> str:
    """Render one report card using its already-resolved placement."""

    body = [f'<article class="figure-card" id="{escape(item.anchor)}">', card_heading_html(heading, spec_anchor)]
    figure_json = item.figure_json
    if figure_json is not None:
        meta, is_table = _figure_metadata(figure_json)
        figure_kind = meta.get("f1ExplorerKind")
        timing_note = meta.get("segmentTimingNote")
        if isinstance(timing_note, str):
            body.append(f'<p class="segment-timing-note">{escape(timing_note)}</p>')
        evidence = meta.get("gapEvidence")
        if isinstance(evidence, list):
            body.append('<details><summary>同ラップ通過差の比較車番・欠測理由</summary>'
                        '<p>路上の直前車ではありません。上流の通過欠落を検出できない場合があります。</p>'
                        '<table><tr><th>車番</th><th>実ラップ</th><th>比較車番</th><th>理由</th></tr>')
            for row in evidence:
                if not isinstance(row, dict):
                    continue
                body.append("<tr>" + "".join(
                    "<td>" + escape(str(row.get(key) if row.get(key) is not None else "不明")) + "</td>"
                    for key in ("driver", "lap", "comparison", "reason")) + "</tr>")
            body.append("</table></details>")
        data_id = f"figure-data-{_slug(item.anchor)}"
        safe_json = figure_json.replace("<", "\\u003c") if figure_json else "{}"
        classes = "plotly-container"
        if is_table:
            classes += " table"
        if figure_kind in ("practiceBest", "qualifyingBest"):
            classes += " best-comparison"
        if figure_kind == "raceLapTime":
            body.append('''<div class="r02-rules"><strong>マーカーの見方</strong><table><thead><tr><th>ラップ開始時の状況</th><th>クリーンラップ</th><th>非クリーンラップ</th></tr></thead><tbody><tr><th>前走車とのギャップが2.000秒以内</th><td><span class="r02-swatch r02-close-clean"></span>白塗り＋チームカラー枠</td><td><span class="r02-swatch r02-close-unclean"></span>白塗り＋細い黒枠</td></tr><tr><th>2.000秒超またはギャップ不明</th><td><span class="r02-swatch r02-normal-clean"></span>チームカラー塗り</td><td><span class="r02-swatch r02-normal-unclean"></span>チームカラー塗り＋細い黒枠</td></tr></tbody></table><p>前走車は順位ではなく、ラップ開始時点で直前にコントロールラインを通過した車です。非クリーンラップにはSC・VSC・黄旗、ピットイン／アウト、計測精度不足などを含みます。判定はラップ開始時点を基準とし、ラップ途中で追いついたケースは含みません。</p></div>''')
        if figure_kind in ("qualifyingSpeed", "practiceSpeed"):
            body.append('''<div class="speed-rules"><strong>速度ラベルの見方</strong><p>太字は、計測地点で前走車が0秒超〜2.000秒以内にいたことを示します。スリップストリームによる速度向上の可能性を示すもので、因果関係を確定するものではありません。<code>SpeedST</code>はFastF1のデータに正確な計測位置・時刻がないため、太字判定の対象外です。Q-02の「トウあり」は太字、「トウなし」は通常表示です。ギャップ不明時も通常表示です。</p></div>''')
        detail_renderer = _DETAIL_RENDERERS.get(figure_kind or "")
        if detail_renderer:
            body.append(detail_renderer(meta))
        kind_attr = ""
        if figure_kind in ("raceLapTime", "raceLapTimeTable") and meta.get("driverNumbers"):
            kind_attr = f' data-figure-kind="{figure_kind}"'
            body.append('<p><a href="#race-driver-filter">表示する車両を変更</a></p>')
        body.append(
            f'<div class="{classes}" data-plotly-source="{escape(data_id)}" '
            f'data-report-section="{escape(item.section)}" '
            f'data-figure-anchor="{escape(item.anchor)}"{kind_attr}></div>'
        )
        body.append(f'<script type="application/json" id="{escape(data_id)}">{safe_json}</script>')
    else:
        encoded = base64.b64encode(item.path.read_bytes()).decode("ascii")
        body.append(f'<img class="zoomable-image" loading="lazy" src="data:image/png;base64,{encoded}" alt="{escape(item.title)}" title="Click to open the image in a new tab">')
    body.append(f'<p class="source">{escape(item.path.name)}</p></article>')
    return "".join(body)


class SessionReport:
    """Collect graph outputs and write one self-contained HTML document."""

    def __init__(
        self,
        session: Any,
        output_dir: str | Path,
        *,
        report_dir: str | Path | None = None,
    ):
        self.session = session
        self.separator_note = ""
        self.loaded_at: datetime | None = None
        self.separator_source: str | None = None
        self.corrections: list[str] | None = []
        self.segment_reason = ""
        self.output_dir = Path(output_dir)
        self.report_dir = Path(report_dir) if report_dir is not None else self.output_dir
        self._items: dict[str, ReportItem] = {}
        self._written_paths: set[Path] = set()
        self._used_anchors: set[str] = set()
        self._token: Token[SessionReport | None] | None = None

    def activate(self) -> None:
        """Make this collector visible to the shared output helpers."""

        if self._token is None:
            self._token = _CURRENT_REPORT.set(self)

    def deactivate(self) -> None:
        """Stop collecting figures for this report."""

        if self._token is not None:
            _CURRENT_REPORT.reset(self._token)
            self._token = None

    def __enter__(self) -> "SessionReport":
        self.activate()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.deactivate()

    def _relative(self, path: str | Path) -> Path:
        candidate = Path(path).resolve()
        for name in ("laptime_table.png", "laptime_graph.png"):
            original = self.output_dir / name
            if candidate == self.png_output_path(original).resolve():
                return Path(name)
        session_dir = self.output_dir.resolve()
        if candidate.parent == session_dir.parent:
            return Path("..") / candidate.name
        if candidate.is_relative_to(session_dir):
            return candidate.relative_to(session_dir)
        return candidate

    def _is_race_session(self) -> bool:
        return is_race_session(getattr(self.session, "name", ""))

    def accepts_output(self, path: str | Path) -> bool:
        return is_spec_output(str(getattr(self.session, "name", "")), self._relative(path))

    def requires_png(self, path: str | Path) -> bool:
        """Keep only the explicitly requested standalone session images."""
        name = self._relative(path).name
        return name == "laptime_table.png" or (name == "laptime_graph.png" and self._is_race_session())

    def png_output_path(self, path: str | Path) -> Path:
        """Place retained PNGs directly in the year directory."""
        path = Path(path)
        if path.name not in {"laptime_table.png", "laptime_graph.png"}:
            return path
        event = getattr(self.session, "event", None)
        if event is None:
            return path
        if not hasattr(event, "year") or not hasattr(event, "RoundNumber"):
            return path
        year = str(event.year)
        directory = self.output_dir.parent.parent
        if directory.name != year:
            directory = self.output_dir / year
        session_name = str(self.session.name).replace(" ", "")
        return directory / f"{event.RoundNumber}_{session_name}_{path.name}"

    def _add(self, path: str | Path, *, figure_json: str | None = None) -> None:
        candidate = Path(path).resolve()
        if figure_json is None and not candidate.is_file():
            return
        relative = self._relative(candidate)
        layout = layout_for_session(str(getattr(self.session, "name", "")))
        spec_key = None
        if layout is not None:
            spec_key = spec_output_key(*layout, relative)
            if spec_key is None:
                return
        if figure_json is None and _is_interactive_telemetry_path(relative):
            return
        # Each declared slot holds one chart, even when a scan finds a filename alias.
        if spec_key == LONG_RUN_KEY:
            key = f"long_runs/{relative.stem.lower()}"
        else:
            key = spec_key or relative.as_posix()
        existing = self._items.get(key)
        if existing is not None and existing.interactive and figure_json is None:
            return
        section = _section_for(relative)
        title = _title_for(relative)
        if existing is None:
            anchor_path = relative.with_suffix("")
            if relative.is_absolute() or relative.parts[0] == "..":
                anchor_path = Path("__external__") / relative.stem
            anchor_base = _slug(f"{section}-{anchor_path.as_posix()}")
            anchor = anchor_base
            suffix = 1
            while anchor in self._used_anchors:
                suffix += 1
                anchor = f"{anchor_base}-{suffix}"
            self._used_anchors.add(anchor)
        else:
            anchor = existing.anchor
        self._items[key] = ReportItem(candidate, title, section, anchor, figure_json, spec_key)

    def register_plotly(self, figure: Any, path: str | Path) -> None:
        """Register interactive figure data independently of a PNG file."""

        figure_json = figure.to_json(validate=False, pretty=False)
        self._add(path, figure_json=figure_json)

    def register_image(self, path: str | Path) -> None:
        """Register an existing image as a static report item."""

        self._add(path)

    def written_output_paths(self) -> tuple[Path, ...]:
        """Return files explicitly registered during this report generation."""
        return tuple(sorted(self._written_paths))

    def record_written_output(self, path: str | Path) -> None:
        """Track a path only after its current-run write has succeeded."""
        self._written_paths.add(Path(path).resolve())

    def image_paths(self) -> tuple[Path, ...]:
        """Return PNG artifacts required by this report or explicitly retained."""
        return tuple(item.path for item in self._items.values()
                     if item.path.is_file() and
                     (not item.interactive or self.requires_png(item.path)))

    def required_png_paths(self) -> tuple[Path, ...]:
        """Return standalone PNGs required by this session's report policy."""
        names = ["laptime_table.png"]
        if self._is_race_session():
            names.append("laptime_graph.png")
        return tuple(self.png_output_path(self.output_dir / name).resolve() for name in names)

    def scan_images(self, extra_paths: Iterable[str | Path] = ()) -> None:
        """Add PNGs not already registered by a save helper."""

        if self.output_dir.is_dir():
            for path in sorted(self.output_dir.rglob("*.png")):
                self.register_image(path)
        if layout_for_session(str(getattr(self.session, "name", ""))) is not None:
            self.register_image(self.output_dir.resolve().parent / "tyres.png")
            for path in self.required_png_paths():
                self.register_image(path)
        for path in extra_paths:
            self.register_image(path)

    def _ordered_items(self) -> list[ReportItem]:
        order = {section: index for index, section in enumerate(_SECTION_ORDER)}
        items = list(self._items.values())
        return sorted(
            items,
            key=lambda item: (order.get(item.section, len(order)), item.path.as_posix()),
        )

    def write(self, output_path: str | Path | None = None, *, extra_paths: Iterable[str | Path] = (),
              scan_existing: bool = True) -> Path:
        """Write an offline report and return its path."""

        if scan_existing:
            self.scan_images(extra_paths)
        else:
            for path in extra_paths:
                self.register_image(path)
        target = Path(output_path) if output_path is not None else self.report_dir / "report.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        items = self._ordered_items()
        plotly_js = _plotly_js()
        session_name = escape(str(getattr(self.session, "name", "Session")))
        event = getattr(self.session, "event", None)
        event_name = escape(str(getattr(event, "EventName", getattr(event, "Location", ""))))
        generated = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        layout = layout_for_session(str(getattr(self.session, "name", "")))
        if layout is not None:
            groups: dict[str, list[tuple[ReportItem, str]]] = {}
            for item in items:
                if item.spec_key is not None:
                    groups.setdefault(item.spec_key, []).append((item, item.title))
            navigation, content = render_spec_sections(*layout, groups, _render_card)
        else:
            nav = ['<a href="#summary">Summary</a>']
            body: list[str] = []
            sections: dict[str, list[ReportItem]] = {section: [] for section in _SECTION_ORDER}
            for item in items:
                sections.setdefault(item.section, []).append(item)
            for section in _SECTION_ORDER[1:]:
                section_items = sections.get(section, [])
                if not section_items:
                    continue
                section_anchor = _slug(section)
                nav.append(f'<a href="#{section_anchor}">{escape(section)}</a>')
                body.append(f'<section class="report-section" id="{section_anchor}"><h2>{escape(section)}</h2>')
                for item in section_items:
                    body.append(_render_card(item, item.title))
                body.append("</section>")

            navigation, content = "".join(nav), "".join(body)

        html = _render_template(
            event_name=event_name,
            session_name=session_name,
            generated=generated,
            session_links=render_session_links(target.parent, str(getattr(self.session, "name", ""))),
            metrics=render_summary(self.session) if self.loaded_at is not None else "",
            quality=render_quality(self.session, items, self.loaded_at, self.separator_source,
                                   self.corrections, self.segment_reason) if self.loaded_at is not None else "",
            separator_note=f"<p>{escape(self.separator_note)}</p>" if self.separator_note else "",
            nav=navigation,
            body=content,
            plotly_js=plotly_js,
        )
        target.write_text(html, encoding="utf-8")
        self._written_paths.add(target.resolve())
        if output_path is None and event is not None:
            try:
                expected = (
                    str(getattr(event, "year")),
                    f'{getattr(event, "RoundNumber")}_{getattr(event, "Location")}',
                    str(getattr(self.session, "name")).replace(" ", ""),
                )
                if self.report_dir.parts[-3:] == expected:
                    from f1_explorer.visualizations.report_index import build_index
                    build_index(self.report_dir.parents[2])
            except (AttributeError, IndexError):
                pass
        return target


def _plotly_js() -> str:
    """Return the bundled Plotly runtime, without a network dependency."""

    from plotly.offline import get_plotlyjs

    return get_plotlyjs()
