"""Graph-data embedding preserves the remaining static session chart data."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

import matplotlib.dates as dates
import matplotlib.pyplot as plt
import pandas as pd
from fastf1.core import Laps
from fastf1.exceptions import DataNotLoadedError

from f1_explorer.visualizations import weather
from f1_explorer.visualizations.embedded_matplotlib import embed_matplotlib
from f1_explorer.visualizations.output import save_matplotlib
from f1_explorer.visualizations.report import SessionReport
from f1_explorer.visualizations.race import tyres


class EmbeddedMatplotlibTest(unittest.TestCase):
    def test_missing_weather_does_not_abort_report(self):
        class MissingWeather:
            @property
            def weather_data(self):
                raise DataNotLoadedError()

        for session in (
            MissingWeather(),
            SimpleNamespace(weather_data=pd.DataFrame()),
            SimpleNamespace(weather_data=pd.DataFrame({"AirTemp": [25]})),
            SimpleNamespace(weather_data=pd.DataFrame({"Time": [pd.NaT], "AirTemp": [25]})),
        ):
            log = Mock()
            with patch.object(weather, "plot_weather") as plot:
                weather.execute(session, log, ".")
            plot.assert_not_called()
            log.warning.assert_called_once()

    def test_weather_without_stream_origin_does_not_use_scheduled_start(self):
        session = SimpleNamespace(date=pd.Timestamp("2026-01-01"), t0_date=pd.NaT,
                                  weather_data=pd.DataFrame({"Time": [pd.Timedelta(0)], "Rainfall": [True]}))
        with patch.object(weather, "save_matplotlib") as save:
            weather.execute(session, Mock(), ".")
        save.assert_not_called()

    def test_partial_weather_keeps_available_charts(self):
        session = SimpleNamespace(t0_date=pd.Timestamp("2026-01-01"), weather_data=pd.DataFrame({
            "Time": pd.to_timedelta([0, 1], unit="s"), "Rainfall": [False, False], "AirTemp": [None, None],
        }))
        with patch.object(weather, "save_matplotlib") as save:
            weather.execute(session, Mock(), ".")
        save.assert_called_once()
        self.assertEqual("./rainfall.png", save.call_args.args[1])

    def test_weather_omits_untimed_rows_and_preserves_gaps(self):
        session = SimpleNamespace(t0_date=pd.Timestamp("2026-01-01"), weather_data=pd.DataFrame({
            "Time": pd.to_timedelta([2, None, 1, 0], unit="s"),
            "Rainfall": pd.Series([True, False, pd.NA, False], dtype="boolean"),
            "AirTemp": [None, 25, None, None],
        }))
        with patch.object(weather, "save_matplotlib") as save:
            weather.execute(session, Mock(), ".")
        save.assert_called_once()
        trace, = embed_matplotlib(save.call_args.args[0]).data
        self.assertEqual(pd.Timestamp(trace.x[-1]), pd.Timestamp("2026-01-01 00:00:02", tz="UTC"))
        dry, missing, wet = trace.y
        self.assertEqual((dry, wet), (0, 1))
        self.assertTrue(pd.isna(missing))

    def test_dates_lines_missing_samples_and_axis_direction(self):
        fig, ax = plt.subplots()
        try:
            times = pd.date_range("2026-09-30T12:00:00", periods=3, freq="min")
            ax.plot(times, [1, float("nan"), 3], color="red", linestyle="--", label="AAA")
            ax.legend()
            ax.invert_yaxis()
            ax.set_xlabel("Time [UTC]")
            result = embed_matplotlib(fig)
            self.assertEqual(result.data[0].line.dash, "dash")
            self.assertEqual(pd.Timestamp(result.data[0].x[0]), pd.Timestamp(times[0], tz="UTC"))
            self.assertEqual(list(result.layout.yaxis.range), list(ax.get_ylim()))
            self.assertIn("null", result.to_json())
            self.assertEqual(result.layout.xaxis.type, "date")
            self.assertTrue(result.data[0].showlegend)
        finally:
            plt.close(fig)

    def test_map_segments_sector_markers_and_labels(self):
        fig, ax = plt.subplots()
        try:
            ax.plot([0, 1, 2], [0, 2, 0], color="red")
            ax.text(1, 2, "1", color="blue")
            ax.scatter([1], [2], s=150, facecolors="white", edgecolors="#00a6ff")
            ax.annotate("S1→S2", (1, 2), xytext=(7, 7), textcoords="offset points")
            ax.set_aspect("equal")
            ax.axis("off")
            result = embed_matplotlib(fig)
            self.assertEqual(list(result.data[0].x), [0, 1, 2])
            self.assertEqual(list(result.data[1].x), [1])
            self.assertEqual([text.text for text in result.layout.annotations], ["1", "S1→S2"])
            self.assertEqual(result.layout.annotations[1].xshift, 7)
            self.assertEqual(result.layout.yaxis.scaleanchor, "x")
            self.assertFalse(result.layout.xaxis.visible)
        finally:
            plt.close(fig)

    def test_annotation_coordinate_callable_and_tuple_keep_zero_shift(self):
        from matplotlib.transforms import Bbox

        fig, ax = plt.subplots()
        try:
            ax.annotate("callable", (1, 2), xytext=(3, 4),
                        textcoords=lambda renderer: Bbox.from_bounds(0, 0, 1, 1))
            ax.annotate("tuple", (1, 2), xytext=(3, 4),
                        textcoords=("data", "axes fraction"))
            result = embed_matplotlib(fig)
            for annotation in result.layout.annotations:
                self.assertEqual(annotation.xshift, 0)
                self.assertEqual(annotation.yshift, 0)
        finally:
            plt.close(fig)

    def test_tyre_history_embeds_bars_stint_boundaries_and_labels_without_png(self):
        laps = Laps(pd.DataFrame({
            "DriverNumber": ["1"] * 3, "LapNumber": [1, 2, 3], "Position": [1] * 3,
            "Compound": ["SOFT"] * 3, "Stint": [1, 1, 2], "TyreLife": [1, 2, 5],
            "FreshTyre": [True, True, False],
        }))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SessionReport(SimpleNamespace(name="Race"), root) as report:
                with patch("matplotlib.figure.Figure.savefig") as save:
                    tyres(Mock(), str(root / "tyres.png"), laps)
                save.assert_not_called()
                self.assertEqual(list(root.glob("*.png")), [])
                import json
                figure_json = report._ordered_items()[0].figure_json
                self.assertIsNotNone(figure_json)
                assert figure_json is not None
                data = json.loads(figure_json)
                layout = data["layout"]
                shapes = layout["shapes"]
                self.assertEqual(
                    [(shape["x0"], shape["x1"], shape["y0"], shape["y1"]) for shape in shapes],
                    [(0.5, 1.5, -0.39, 0.39), (1.5, 2.5, -0.39, 0.39), (2.5, 3.5, -0.39, 0.39)],
                )
                self.assertEqual([shape["fillcolor"] for shape in shapes], ["rgba(255,0,0,1.0)"] * 3)
                annotations = layout["annotations"]
                self.assertEqual([text["text"] for text in annotations], ["1 N", "2", "5 U"])
                self.assertEqual([(text["x"], text["y"]) for text in annotations], [(1, 0), (2, 0), (3, 0)])
                self.assertEqual(layout["yaxis"]["ticktext"], ["1"])
                self.assertEqual(layout["xaxis"]["range"], [0.5, 3.5])
                self.assertAlmostEqual(layout["yaxis"]["range"][0], 0.429)
                self.assertAlmostEqual(layout["yaxis"]["range"][1], -0.429)
                self.assertEqual(layout["legend"]["title"]["text"], "Compound")
                legend_labels = {trace.get("name") for trace in data["data"]}
                self.assertTrue({"SOFT", "Stint start / tyre change"}.issubset(legend_labels))
                boundaries = [(trace["x"], trace["y"]) for trace in data["data"] if trace.get("mode") == "lines"]
                self.assertEqual(boundaries, [([0.5, 0.5], [-0.39, 0.39]), ([2.5, 2.5], [-0.39, 0.39])])
                html = report.write(scan_existing=False).read_text()
                self.assertTrue('data-plotly-source=' in html)
                self.assertFalse('<img class="zoomable-image"' in html)
                self.assertEqual(report.image_paths(), ())

    def test_weather_output_embeds_graph_without_image_rendering(self):
        from f1_explorer.visualizations.weather import plot_weather

        session = SimpleNamespace(name="Practice 1", t0_date=pd.Timestamp("2026-09-30"),
                                  weather_data=pd.DataFrame({
                                      "Time": pd.to_timedelta([0, 60], unit="s"), "Rainfall": [0, 1],
                                  }))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with SessionReport(session, root) as report:
                with patch("matplotlib.figure.Figure.savefig") as save:
                    plot_weather(session, Mock(), "Rainfall", str(root / "rainfall.png"))
                save.assert_not_called()
                self.assertEqual(list(root.glob("*.png")), [])
                self.assertEqual(len(report._ordered_items()), 1)

    def test_unsupported_artist_fails_and_closes_figure(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fig, ax = plt.subplots()
            ax.imshow([[1, 2], [3, 4]])
            with SessionReport(SimpleNamespace(name="Practice 1"), root):
                with self.assertRaisesRegex(ValueError, "Raster artists"):
                    save_matplotlib(fig, root / "rainfall.png", Mock())
            self.assertFalse(plt.fignum_exists(fig.number))
