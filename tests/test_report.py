"""Tests for the self-contained session report."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pandas as pd
import plotly.graph_objects as go

from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.long_run import LongRunDecision
from f1_explorer.visualizations.report import SessionReport, _render_template, current_report
from f1_explorer.visualizations.qualifying_layout import QUALIFYING_SECTIONS, organize_qualifying_report_html
from f1_explorer.visualizations.report_layout import (
    LayoutItem,
    LayoutSection,
    PRACTICE_SECTIONS,
    RACE_SECTIONS,
    organize_session_report_html,
    render_spec_sections,
)
from unittest.mock import MagicMock, patch
from f1_explorer.visualizations.output import save_matplotlib, save_plotly


class SessionReportTest(unittest.TestCase):
    def test_unknown_outputs_are_neither_saved_nor_scanned(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SessionReport(SimpleNamespace(name="Practice 1"), root) as report:
                unknown = root / "unknown.png"
                figure = MagicMock()
                with patch("f1_explorer.visualizations.output.plt.close") as close:
                    save_matplotlib(figure, unknown, MagicMock())
                figure.savefig.assert_not_called()
                close.assert_called_once_with(figure)
                save_plotly(figure, unknown, MagicMock(), width=640, height=640)
                figure.write_image.assert_not_called()
                unknown.write_bytes(b"old image")
                report.scan_images()
                self.assertEqual([], report._ordered_items())

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_png_rebuild_discovers_weekend_and_retained_race_images(self, _runtime):
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "2026" / "1_GP" / "Race"
            output.mkdir(parents=True)
            event = SimpleNamespace(year=2026, RoundNumber=1)
            report = SessionReport(SimpleNamespace(name="Race", event=event), output)
            for path in (*report.required_png_paths(), output / "tyres.png", output.parent / "tyres.png"):
                path.write_bytes(b"saved")
            self.assertNotIn('<article ', report.write(scan_existing=False).read_text())
            html = report.write().read_text()
            self.assertEqual(re.findall(r'<span id="(r-[^"]+)"', html),
                             ["r-07", "r-08", "r-12", "r-13"])

    def test_sprint_qualifying_has_exactly_26_declared_cards(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "SprintQualifying"
            output.mkdir()
            report = SessionReport(SimpleNamespace(name="Sprint Qualifying"), output)
            for _, _, entries in QUALIFYING_SECTIONS:
                for key, _ in entries:
                    path = root / "tyres.png" if key == "weekend tyres" else output / (key.replace(" ", "_") + ".png")
                    path.write_bytes(b"placeholder")
                    report.register_image(path)
            (output / "sector1time.png").write_bytes(b"obsolete")
            html = report.write().read_text()
            self.assertEqual(re.findall(r'<h3>\[(Q-\d+)\]', html),
                             [f"Q-{number:02}" for number in range(1, 27)])
            self.assertNotIn("additional-figures", html)
            self.assertNotIn("sector1time.png", html)

    def test_line_charts_are_assigned_to_session_report_sections(self) -> None:
        cases = (
            ("Race", "gap_top_graph.png", "Race"),
            ("Sprint", "gap_top_graph.png", "Race"),
            ("Qualifying", "laptime_by_lap_number.png", "Run Volume"),
            ("Practice 1", "long_runs/SOFT.png", "Long Runs"),
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for session_name, filename, expected_section in cases:
                with self.subTest(session=session_name):
                    output_dir = root / session_name
                    output_dir.mkdir()
                    line_path = output_dir / filename
                    line_path.parent.mkdir(parents=True, exist_ok=True)
                    line_path.write_bytes(b"placeholder")
                    telemetry_path = output_dir / "time_distance_delta.png"
                    telemetry_path.write_bytes(b"placeholder")
                    session = SimpleNamespace(
                        name=session_name,
                        event=SimpleNamespace(EventName="GP", Location="GP"),
                    )
                    report = SessionReport(session, output_dir)
                    line = go.Figure(data=[go.Scatter(x=[1, 2], y=[3, 4], mode="lines")])
                    report.register_plotly(line, line_path)
                    report.register_plotly(line, telemetry_path)

                    html = report.write().read_text(encoding="utf-8")

                    self.assertIn(f'data-report-section="{expected_section}"', html)
                    if session_name not in {"Race", "Sprint"}:
                        self.assertIn('data-report-section="Telemetry"', html)

    def test_practice_and_race_layouts_match_declared_order(self) -> None:
        for session_name, sections, prefix in (
            ("Practice 1", PRACTICE_SECTIONS, "P"),
            ("Race", RACE_SECTIONS, "R"),
        ):
            entries = [item for section in sections for item in section.items]
            cards = []
            for i, item in enumerate(reversed(entries)):
                title = "Tyres" if item.key in {"session tyres", "weekend tyres"} else item.key
                article_id = f"{item.key.replace(' ', '-')}-{i}"
                if item.key == "weekend tyres":
                    article_id = f"external-tyres-{i}"
                cards.append(f'<article id="{article_id}"><h3>{title}</h3></article>')
            result = organize_session_report_html('<nav></nav><main>' + ''.join(cards) + '</main>', session_name)
            expected = [f'[{prefix}-{i:02d}] {item.title}' for i, item in enumerate(entries, 1)
                        if prefix != "P" or i not in {14, 15, 16, 18}]
            self.assertEqual(re.findall(r'<h3>(.*?)</h3>', result), expected)
            self.assertEqual(organize_session_report_html(result, session_name), result)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_sparse_report_links_match_registered_paths(self, _runtime):
        cases = (
            ("Practice 1", [
                ("p-07-3", "long_runs/HARD.png"), ("p-07-5", "long_runs/WET.png"),
                ("p-17", "speed_on_track.png"), ("p-27", "../tyres.png"),
            ]),
            ("Qualifying", [("q-04", "laptime_table.png"), ("q-22", "../tyres.png")]),
            ("Race", [
                ("r-07", "laptime_graph.png"), ("r-08", "laptime_table.png"),
                ("r-12", "tyres.png"), ("r-13", "../tyres.png"),
            ]),
        )
        for session_name, expected in cases:
            with self.subTest(session=session_name), TemporaryDirectory() as temporary:
                output = Path(temporary) / "2026" / "1_GP" / session_name
                event = SimpleNamespace(year=2026, RoundNumber=1)
                report = SessionReport(SimpleNamespace(name=session_name, event=event), output)
                for _, relative in reversed(expected):
                    path = report.png_output_path(output / relative)
                    report.register_plotly(go.Figure(go.Scatter(name=relative)), path)
                if session_name == "Practice 1":
                    for stem in ("speed_distance", "throttle", "brake", "shift_on_track"):
                        report.register_plotly(go.Figure(), output / f"{stem}.png")

                html = report.write(scan_existing=False).read_text()
                cards = re.findall(r'<article\b.*?</article>', html, re.S)
                self.assertEqual(len(cards), len(expected))
                for card, (anchor, relative) in zip(cards, expected):
                    self.assertIn(f'id="{anchor}"', card)
                    heading = re.search(r'<h3>(.*?)</h3>', card)[1]
                    self.assertIn(f'<a href="#{anchor}">{heading}</a>', html)
                    figure = json.loads(re.search(r'<script[^>]*>(.*?)</script>', card, re.S)[1])
                    self.assertEqual(figure["data"][0]["name"], relative)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_unknown_session_keeps_generic_sections_and_unlisted_figures(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Testing"), root)
            report.register_plotly(go.Figure(), root / "custom_chart.png")
            html = report.write(scan_existing=False).read_text()
            self.assertIn('<a href="#static-graphs">Static Graphs</a>', html)
            self.assertIn('<h3>Custom Chart</h3>', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="// runtime")
    def test_template_markers_in_event_and_trace_are_literal(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            event = SimpleNamespace(EventName="GP @@BODY@@")
            report = SessionReport(SimpleNamespace(name="Race", event=event), root)
            report.register_plotly(go.Figure(go.Scatter(name="@@PLOTLY_JS@@")), root / "position.png")
            html = report.write().read_text()
            self.assertIn("<h1>F1 Explorer — GP @@BODY@@ / Race</h1>", html)
            self.assertEqual(html.count('<article class="figure-card"'), 1)
            self.assertIn('"name":"@@PLOTLY_JS@@"', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_special_layout_keys_do_not_admit_unrelated_pngs(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("long_run", "weekend_tyres", "session_tyres"):
                (root / f"{name}.png").write_bytes(b"obsolete")
            for session in ("Practice 1", "Qualifying", "Race"):
                with self.subTest(session=session):
                    report = SessionReport(SimpleNamespace(name=session), root)
                    html = report.write().read_text()
                    self.assertNotIn('<article class="figure-card"', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_repeated_image_scans_preserve_card_anchor(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "position.png").write_bytes(b"image")
            report = SessionReport(SimpleNamespace(name="Race"), root)
            for _ in range(2):
                html = report.write().read_text()
                self.assertIn('<article class="figure-card" id="race-position">', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_weekend_tyres_only_come_from_the_current_event(self, _runtime):
        with TemporaryDirectory() as temporary:
            event = Path(temporary) / "current"
            session = event / "Race"
            report = SessionReport(SimpleNamespace(name="Race"), session)
            for path in (event / "tyres.png", event.parent / "other" / "tyres.png",
                         session / "__external__" / "tyres.png"):
                report.register_plotly(go.Figure(go.Scatter(name=str(path))), path)
            html = report.write(scan_existing=False).read_text()
            self.assertEqual(html.count('id="r-13"'), 1)
            figure = json.loads(re.search(r'<script type="application/json"[^>]*>(.*?)</script>', html, re.S)[1])
            self.assertEqual(figure["data"][0]["name"], str(event / "tyres.png"))

    def test_unknown_template_markers_stay_literal(self):
        with TemporaryDirectory() as temporary:
            template = Path(temporary) / "template.html"
            template.write_text(
                "<h1>@@EVENT_NAME@@ @@UNKNOWN_MARKER@@</h1><main>@@BODY@@</main>",
                encoding="utf-8",
            )
            with patch("f1_explorer.visualizations.report._TEMPLATE_PATH", template):
                html = _render_template(event_name="GP", body="body")

        self.assertEqual(html, "<h1>GP @@UNKNOWN_MARKER@@</h1><main>body</main>")

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_generic_chart_anchors_handle_literal_numeric_suffixes(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Testing"), root)
            for name in ("a_b", "a-b", "a-b-2"):
                report.register_plotly(go.Figure(go.Scatter(name=name)), root / f"{name}.png")
            html = report.write(scan_existing=False).read_text()
            sources = re.findall(r'data-plotly-source="([^"]+)"', html)
            self.assertEqual(len(set(sources)), 3)
            for source in sources:
                self.assertEqual(html.count(f'id="{source}"'), 1)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_compound_filename_alias_preserves_interactive_card(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Practice 1"), root)
            folder = root / "long_runs"
            folder.mkdir()
            report.register_plotly(go.Figure(), folder / "SOFT.png")
            (folder / "soft.png").write_bytes(b"old image")
            html = report.write().read_text()
            self.assertEqual(html.count('id="p-07-1"'), 1)
            self.assertIn('data-plotly-source=', html)

    def test_legacy_map_branches_keep_unique_numbers_and_escaped_titles(self):
        cards = ('<article id="telemetry-speed-on-track-1-a"><h3>S1 — A &amp; B</h3></article>'
                 '<article id="telemetry-speed-on-track-2-b"><h3>Soft</h3></article>')
        html = organize_qualifying_report_html(f'<nav></nav><main>{cards}</main>')
        self.assertEqual(organize_qualifying_report_html(html), html)
        self.assertIn(" — S1 — A &amp; B</h3>", html)
        anchors = re.findall(r'<span id="([^"]+)"', html)
        self.assertEqual(len(set(anchors)), 2)

    def test_qualifying_spec_numbers_preserve_content_and_are_idempotent(self) -> None:
        original = (
            '<nav>old navigation</nav><main>'
            '<article class="figure-card" id="timing-2"><h3>Laptime By Timing</h3>'
            '<script type="application/json">{"data":[]}</script></article>'
            '<article id="weather"><h3>Air Temp</h3></article>'
            '<article id="unknown"><h3>Unknown</h3></article></main>'
        )
        numbered = organize_qualifying_report_html(original)
        self.assertIn('<h3>[Q-05] 時刻別のラップタイム推移</h3>', numbered)
        self.assertIn('<h3>[Q-23] 気温の推移</h3>', numbered)
        self.assertNotIn('<article id="unknown">', numbered)
        self.assertIn('<script type="application/json">{"data":[]}</script>', numbered)
        self.assertIn('id="timing-2"', numbered)
        self.assertEqual(organize_qualifying_report_html(numbered), numbered)

    def test_qualifying_order_titles_links_and_spec_match(self) -> None:
        entries = [item for _, _, items in QUALIFYING_SECTIONS for item in items]
        html = '<nav></nav><main>' + ''.join(
            f'<article id="old-{i}"><h3>[Q-99] {name}</h3></article>'
            for i, (name, _) in reversed(list(enumerate(entries)))
        ) + '</main>'
        result = organize_qualifying_report_html(html)
        expected = [f'[Q-{i:02d}] {title}' for i, (_, title) in enumerate(entries, 1)]
        self.assertEqual(re.findall(r'<h3>(.*?)</h3>', result), expected)
        spec = (Path(__file__).resolve().parents[1] / 'specs/QUALIFYING.md').read_text()
        self.assertEqual(re.findall(r'^### (\[Q-\d+\] .*)$', spec, re.M), expected)
        self.assertEqual(re.findall(r'^## ([1-6]\. .*)$', spec, re.M),
                         [title for _, title, _ in QUALIFYING_SECTIONS])
        ids = re.findall(r'\bid="([^"]+)"', result)
        self.assertEqual(len(ids), len(set(ids)))
        for anchor in re.findall(r'href="#([^"]+)"', result):
            self.assertTrue(anchor == 'summary' or anchor in ids)

    def test_spec_numbers_are_only_added_to_qualifying_reports(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "flat_out.png"
            image.write_bytes(b"placeholder")
            for name in ("Qualifying", "Sprint Qualifying", "Race", "Practice 1"):
                with self.subTest(session=name):
                    report = SessionReport(SimpleNamespace(name=name), root)
                    html = report.write().read_text()
                    self.assertEqual('[Q-09] 自己最速ラップの全開率' in html, 'Qualifying' in name)

    def test_report_contains_interactive_and_static_items_in_one_file(self) -> None:
        with TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "Qualifying"
            output_dir.mkdir()
            static_path = output_dir / "air_temp.png"
            static_path.write_bytes(b"not-a-real-image")
            interactive_path = output_dir / "laptime_by_lap_number.png"
            interactive_path.write_bytes(b"placeholder")
            external = Path(temporary) / "tyres.png"
            external.write_bytes(b"weekend")

            session = SimpleNamespace(
                name="Qualifying",
                event=SimpleNamespace(EventName="Test <GP>", Location="Test"),
            )
            report = SessionReport(session, output_dir)
            report.activate()
            self.assertIs(current_report(), report)
            report.register_plotly(
                go.Figure(data=[go.Scatter(x=[1, 2], y=[3, 4], mode="lines")]),
                interactive_path,
            )
            report.deactivate()
            self.assertIsNone(current_report())
            report_path = report.write(extra_paths=(external,))

            html = report_path.read_text(encoding="utf-8")
            self.assertIn("id=\"summary\"", html)
            self.assertNotIn("id=\"additional-figures\"", html)
            self.assertIn("plotly-container", html)
            self.assertIn(".plotly-container.best-comparison", html)
            self.assertIn("data:image/png;base64,", html)
            self.assertIn("zoomable-image", html)
            self.assertNotIn('data-image-path=', html)
            self.assertIn("tyres.png", html)
            self.assertIn('data-report-section="Run Volume"', html)
            self.assertIn('class="dual-range"', html)
            self.assertIn('output.value = `${low.toFixed(3)} – ${high.toFixed(3)}`', html)
            self.assertNotIn("figure.layout.yaxis.rangeslider", html)
            self.assertIn('node.on("plotly_buttonclicked"', html)
            self.assertIn("const explicitYAxisRange", html)
            self.assertIn('event["yaxis.autorange"] !== true', html)
            self.assertIn('"yaxis.range": [Math.max(...allYValues), Math.min(...allYValues)]', html)
            self.assertNotIn('<script src="https://', html)
            self.assertEqual(html.count("window.Plotly.newPlot"), 1)
            self.assertIn("box-sizing: border-box", html)
            self.assertIn("max-width: 100%", html)
            self.assertIn("overflow-x: hidden", html)

    def test_report_is_stable_and_escapes_embedded_figure_json(self) -> None:
        with TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "session"
            output_dir.mkdir()
            interactive_path = output_dir / "laptime_table.png"
            interactive_path.write_bytes(b"placeholder")
            figure = go.Figure(
                data=[go.Scatter(x=[1], y=["<script>alert(1)</script>"])]
            )
            session = SimpleNamespace(
                name="Practice 1",
                event=SimpleNamespace(EventName="GP", Location="GP"),
            )
            report = SessionReport(session, output_dir)
            report.register_plotly(figure, interactive_path)
            path = report.write()
            html = path.read_text(encoding="utf-8")
            self.assertNotIn("</script>alert(1)", html)
            self.assertIn(r"\\u003cscript\\u003e", json.dumps(html))

    def test_race_report_omits_laptime_by_timing(self) -> None:
        with TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "Race"
            output_dir.mkdir()
            timing_path = output_dir / "laptime_by_timing.png"
            timing_path.write_bytes(b"placeholder")
            session = SimpleNamespace(
                name="Race",
                event=SimpleNamespace(EventName="GP", Location="GP"),
            )
            report = SessionReport(session, output_dir)
            report.register_image(timing_path)

            html = report.write().read_text(encoding="utf-8")
            self.assertNotIn("laptime_by_timing.png", html)

    def test_driver_track_images_are_replaced_by_interactive_figures(self) -> None:
        with TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "Qualifying"
            for directory, filename in (
                ("speed_on_track", "1_VER.png"),
                ("speed_on_track", "11_PER.png"),
                ("shift_on_track", "1_VER.png"),
            ):
                path = output_dir / directory / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"placeholder")

            speed_path = output_dir / "speed_on_track.png"
            shift_path = output_dir / "shift_on_track.png"
            speed_path.write_bytes(b"placeholder")
            shift_path.write_bytes(b"placeholder")

            session = SimpleNamespace(
                name="Qualifying",
                event=SimpleNamespace(EventName="GP", Location="GP"),
            )
            report = SessionReport(session, output_dir)
            figure = go.Figure(data=[go.Scatter(x=[0, 1], y=[0, 1])])
            report.register_plotly(figure, speed_path)
            report.register_plotly(figure, shift_path)
            html = report.write().read_text(encoding="utf-8")

            self.assertNotIn('<details class="figure-group">', html)
            self.assertIn('data-plotly-source="figure-data-telemetry-speed-on-track"', html)
            self.assertNotIn('data-plotly-source="figure-data-telemetry-shift-on-track"', html)
            self.assertNotIn("1_VER.png", html)
            self.assertNotIn("11_PER.png", html)
            self.assertIn('id="telemetry-comparison"', html)

    def test_interactive_telemetry_replaces_static_category_images(self) -> None:
        with TemporaryDirectory() as temporary:
            output_dir = Path(temporary) / "Qualifying"
            static_path = output_dir / "brake" / "1-5.png"
            static_path.parent.mkdir(parents=True)
            static_path.write_bytes(b"placeholder")
            interactive_path = output_dir / "time_distance_delta.png"
            interactive_path.write_bytes(b"placeholder")

            session = SimpleNamespace(
                name="Qualifying",
                event=SimpleNamespace(EventName="GP", Location="GP"),
            )
            report = SessionReport(session, output_dir)
            report.register_image(static_path)
            report.register_plotly(go.Figure(data=[go.Scatter(x=[0, 1], y=[0, 1])]), interactive_path)
            html = report.write().read_text(encoding="utf-8")

            self.assertIn('data-plotly-source="figure-data-telemetry-time-distance-delta"', html)
            self.assertNotIn("1-5.png", html)

    def test_report_can_be_written_outside_the_image_directory(self) -> None:
        with TemporaryDirectory() as temporary:
            image_dir = Path(temporary) / "images/session"
            report_dir = Path(temporary) / "reports/session"
            image_path = image_dir / "air_temp.png"
            image_path.parent.mkdir(parents=True)
            image_path.write_bytes(b"placeholder")
            session = SimpleNamespace(
                name="Practice 1",
                event=SimpleNamespace(EventName="GP", Location="GP"),
            )

            report = SessionReport(session, image_dir, report_dir=report_dir)
            path = report.write()

            self.assertEqual(path, report_dir / "report.html")
            self.assertTrue(path.is_file())
            self.assertIn("air_temp.png", path.read_text(encoding="utf-8"))

    def test_long_run_selection_details_escape_and_include_all_excluded(self):
        records = [
            asdict(LongRunDecision(Driver(1, "<driver>", "Team"), None, "<SOFT>",
                                   (None,), None, "lap", False,
                                   ("missing", "deleted"))),
            asdict(LongRunDecision(Driver(2, "Driver", "Team"), 2, "SOFT",
                                   (4, 5), "00:10:00", "phase", False,
                                   ("qualifying_other_stint",))),
        ]
        figure = go.Figure()
        figure.update_layout(meta={"f1ExplorerKind": "longRunSelection",
                                   "longRunSelection": records})
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SessionReport(SimpleNamespace(name="Practice 1"), root) as report:
                report.register_plotly(figure, root / "long_runs" / "SOFT.png")
                html = report.write().read_text()
        self.assertIn("<details>", html)
        self.assertIn("ロングラン候補の採否一覧", html)
        self.assertIn("&lt;driver&gt;", html)
        self.assertIn("&lt;SOFT&gt;", html)
        self.assertNotIn("<driver>", html)
        self.assertIn("qualifying_other_stint", html)
        self.assertIn("燃料・路面進化の補正なし", html)
        self.assertIn("トラフィックはタイム差による推定", html)

    def test_gap_evidence_is_escaped_and_stays_in_existing_table_card(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            figure = go.Figure(go.Table(header={"values": ["Lap", "D"]},
                                        cells={"values": [[1], ["---"]]}))
            figure.update_layout(meta={"gapEvidence": [
                {"driver": "<driver>", "lap": 1, "comparison": None, "reason": "ambiguous_comparison"}]})
            with SessionReport(SimpleNamespace(name="Sprint"), root) as report:
                report.register_plotly(figure, root / "gap_ahead_table.png")
                html = report.write().read_text()
        self.assertIn("同ラップ通過差の比較車番・欠測理由", html)
        self.assertIn("&lt;driver&gt;", html)
        self.assertNotIn("<driver>", html)
        self.assertIn("ambiguous_comparison", html)

    def test_segment_timing_note_is_visible_and_escaped(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            figure = go.Figure(go.Table(header={"values": ["segment"]}, cells={"values": [[1]]}))
            figure.update_layout(meta={"segmentTimingNote": "補間推定値 <精度保証なし>"})
            with SessionReport(SimpleNamespace(name="Practice 1"), root) as report:
                report.register_plotly(figure, root / "corners_durations.png")
                html = report.write().read_text()
        self.assertIn('<p class="segment-timing-note">補間推定値 &lt;精度保証なし&gt;</p>', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_race_selection_precedes_navigation_and_links_only_interactive_cards(self, _runtime):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Sprint"), root)
            chart = go.Figure(go.Scatter(x=[1], y=[80]))
            chart.update_layout(meta={"f1ExplorerKind": "raceLapTime", "driverNumbers": ["7"],
                                      "driverNames": ["ALT"], "driverTeams": [None]})
            report.register_plotly(chart, root / "laptime_by_lap_number.png")
            table = root / "laptime_table.png"
            table.write_bytes(b"png")
            report.register_image(table)
            html = report.write(scan_existing=False).read_text()
        self.assertLess(html.index('id="race-driver-filter"'), html.index("<nav>"))
        self.assertIn('data-figure-kind="raceLapTime"', html)
        self.assertNotIn('data-figure-kind="raceLapTimeTable"', html)
        self.assertEqual(html.count('href="#race-driver-filter"'), 1)
        self.assertIn('class="zoomable-image"', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_card_kind_comes_from_layout_meta(self, _runtime):
        cases = (
            ("raceLapTime", 'class="r02-rules"'),
            ("practiceSpeed", 'class="speed-rules"'),
            ("qualifyingSpeed", 'class="speed-rules"'),
            ("practiceBest", 'class="plotly-container best-comparison"'),
            ("qualifyingBest", 'class="plotly-container best-comparison"'),
        )
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for kind, marker in cases:
                for location, pretty in (("layout", False), ("layout", True), ("trace", False)):
                    with self.subTest(kind=kind, location=location, pretty=pretty):
                        meta = {"label": "example", "f1ExplorerKind": kind}
                        figure = {"data": [{"type": "scatter"}], "layout": {}}
                        owner = figure["layout"] if location == "layout" else figure["data"][0]
                        owner["meta"] = meta
                        payload = json.dumps(figure, indent=2, sort_keys=True) if pretty else json.dumps(
                            figure, separators=(",", ":"))
                        report = SessionReport(SimpleNamespace(name="Race"), root)
                        report.register_plotly(MagicMock(**{"to_json.return_value": payload}),
                                               root / "laptime_by_lap_number.png")
                        html = report.write().read_text()
                        self.assertIn('data-plotly-source="figure-data-', html)
                        self.assertEqual(marker in html, location == "layout")

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_table_style_uses_only_actual_table_traces(self, _runtime):
        table = {"type": "table"}
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for trace_type in ("scatter", "table"):
                with self.subTest(trace_type=trace_type):
                    figure = {"data": [{"type": trace_type}],
                              "layout": {"template": {"data": {"table": [table]}}}}
                    payload = json.dumps(figure, indent=2) if trace_type == "table" else json.dumps(
                        figure, separators=(",", ":"))
                    report = SessionReport(SimpleNamespace(name="Race"), root)
                    report.register_plotly(MagicMock(**{"to_json.return_value": payload}),
                                           root / "gap_ahead_table.png")
                    html = report.write().read_text()
                    css = "plotly-container table" if trace_type == "table" else "plotly-container"
                    self.assertIn(f'class="{css}" data-plotly-source=', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_report_renders_summary_sibling_links_and_anchored_figures(self, _runtime) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            event = root / "2026" / "1_Test GP"
            current = event / "Race"
            sibling = event / "Qualifying"
            sibling.mkdir(parents=True)
            (sibling / "report.html").write_text("sibling", encoding="utf-8")
            laps = pd.DataFrame({
                "DriverNumber": ["1"], "Driver": ["VER"], "LapNumber": [1],
                "LapTime": pd.to_timedelta([90.0], unit="s"), "Deleted": [False],
            })
            session = SimpleNamespace(name="Race", event=SimpleNamespace(year=2026, RoundNumber=1), laps=laps)
            report = SessionReport(session, current)
            report.loaded_at = datetime.now(timezone.utc)
            table = go.Figure(go.Table(header={"values": ["Lap"]}, cells={"values": [[1]]}))
            report.register_plotly(table, current / "gap_ahead_table.png")
            html = report.write(scan_existing=False).read_text()

            self.assertNotIn("@@", html)
            self.assertIn('<aside class="metrics" id="key-metrics"', html)
            self.assertIn('<nav class="session-links"', html)
            self.assertIn('<a href="../Qualifying/report.html">Q</a>', html)
            self.assertIn('aria-current="page"', html)
            self.assertIn('data-figure-anchor="race-gap-ahead-table"', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_race_pace_card_renders_evidence_details_and_r18_anchor(self, _runtime) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Race"), root)
            figure = go.Figure(go.Table(header={"values": ["車両"]}, cells={"values": [["VER (1)"]]}))
            figure.update_layout(meta={
                "f1ExplorerKind": "racePace",
                "racePace": {
                    "reference": {"number": 1, "name": "VER"},
                    "traffic_threshold": 1.0,
                    "windows": [{"variant": "補正なし", "compound": "SOFT",
                                 "lap_range": [2, 10], "tyre_life_range": None}],
                    "exclusions": [{"number": 2, "driver": "<NOR>", "lap": 1, "stint": 1,
                                    "compound": "SOFT", "reasons": ["start"], "detail": ""}],
                },
            })
            report.register_plotly(figure, root / "race_pace.png")
            html = report.write(scan_existing=False).read_text()

            self.assertIn('<span id="r-18"', html)
            self.assertIn('[R-18] 車両・スティント・コンパウンド別のレースペース比較', html)
            self.assertIn('<details class=\'race-pace-details\'>', html)
            self.assertIn('スタート周（実ラップ1） [start]', html)
            self.assertIn('&lt;NOR&gt;', html)
            self.assertNotIn('<NOR>', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_pair_gap_card_renders_r19_anchor_and_escaped_details(self, _runtime) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = SessionReport(SimpleNamespace(name="Race"), root)
            figure = go.Figure(go.Scatter(x=[1, 2], y=[-1.0, -2.0], mode="lines"))
            figure.update_layout(meta={
                "f1ExplorerKind": "pairGap",
                "pairGap": {
                    "driverLabels": ["VER (1)", "NOR (2)"],
                    "initialA": 1, "initialB": 2,
                    "statusSpans": [{"kind": "safety_car", "start": 2, "end": 3}],
                    "events": {"1-2": [{"lap": 2, "kind": "penalty", "driver": 1,
                                        "detail": "5 SECOND PENALTY <CAR 1>"}]},
                },
            })
            report.register_plotly(figure, root / "pair_gap.png")
            html = report.write(scan_existing=False).read_text()

            self.assertIn('<span id="r-19"', html)
            self.assertIn('[R-19] 任意の2台間のギャップとイベント', html)
            self.assertIn('<details class=\'pair-gap-details\'>', html)
            self.assertIn('5 SECOND PENALTY &lt;CAR 1&gt;', html)
            self.assertNotIn('5 SECOND PENALTY <CAR 1>', html)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_report_inlines_browser_runtime_without_external_scripts(self, _runtime) -> None:
        with TemporaryDirectory() as temporary:
            html = SessionReport(SimpleNamespace(name="Race"), Path(temporary)).write().read_text()
        self.assertNotIn("<script src=", html)
        self.assertNotIn("@@REPORT_JS@@", html)
        self.assertIn("const parseFragment", html)

    def test_spec_sections_consume_declared_slots(self) -> None:
        sections = (
            LayoutSection("first", "1. First", (LayoutItem("shared", "Shared"),)),
            LayoutSection("second", "2. Second", (LayoutItem("shared", "Shared again"),)),
        )
        rendered = []

        def render_card(card: str, heading: str, anchor: str) -> str:
            rendered.append((card, anchor))
            return f'<article id="{anchor}">{card}</article>'

        nav, body = render_spec_sections("Q", sections, {"shared": [("card", "card")]}, render_card)

        self.assertEqual(rendered, [("card", "q-01")])
        self.assertIn('<a href="#first">', nav)
        self.assertIn('<a href="#q-01">', body)
        self.assertEqual(body.count("<article"), 1)


if __name__ == "__main__":
    unittest.main()
