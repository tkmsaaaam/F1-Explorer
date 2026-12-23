"""Tests for the headline metrics panel of a session report."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd

from f1_explorer.visualizations.report import SessionReport
from f1_explorer.visualizations.summary import key_metrics, render_summary


def _session(laps: pd.DataFrame, results: pd.DataFrame | None = None) -> SimpleNamespace:
    return SimpleNamespace(name="Race", laps=laps, results=results)


class KeyMetricsTest(unittest.TestCase):
    def test_fastest_lap_excludes_deleted_and_invalid_laps(self) -> None:
        laps = pd.DataFrame({
            "DriverNumber": ["1", "2", "3", "4"],
            "Driver": ["VER", "NOR", "BAD", "DEL"],
            "LapNumber": [5, 6, 7, 8],
            "LapTime": pd.to_timedelta([86.055, 85.5, -1.0, 80.0], unit="s"),
            "Deleted": [False, False, False, True],
            "Sector1Time": pd.to_timedelta([22.1, 21.9, 1.0, 20.0], unit="s"),
            "Sector2Time": pd.to_timedelta([31.2, 30.8, 1.0, 30.0], unit="s"),
            "Sector3Time": pd.to_timedelta([32.7, 32.8, 1.0, 30.0], unit="s"),
            "PitInTime": [pd.NaT, pd.Timestamp("2026-01-01 00:01:00"), pd.NaT, pd.NaT],
        })
        results = pd.DataFrame({"Position": [1, 2], "DriverNumber": ["1", "2"], "Driver": ["VER", "NOR"]})

        metrics = key_metrics(_session(laps, results))

        self.assertEqual(metrics["最速ラップ"], "NOR（#2） 1:25.500（6周目）")
        self.assertEqual(metrics["1位"], "VER（#1）")
        self.assertEqual(metrics["タイム記録"], "2 / 4 周")
        self.assertEqual(metrics["走行台数"], "4 台")
        self.assertEqual(metrics["ピットイン"], "1 回")
        self.assertEqual(metrics["S1最速"], "NOR（#2） 21.900s")
        self.assertEqual(metrics["S2最速"], "NOR（#2） 30.800s")
        self.assertEqual(metrics["S3最速"], "VER（#1） 32.700s")

    def test_undecided_deletion_is_counted_without_affecting_fastest_lap(self) -> None:
        laps = pd.DataFrame({
            "DriverNumber": ["1", "2"],
            "Driver": ["VER", "NOR"],
            "LapNumber": [1, 2],
            "LapTime": pd.to_timedelta([90.0, 88.0], unit="s"),
            "Deleted": [False, None],
        })
        metrics = key_metrics(_session(laps))
        self.assertEqual(metrics["最速ラップ"], "VER（#1） 1:30.000（1周目）")
        self.assertEqual(metrics["タイム記録"], "1 / 2 周（削除未判定 1 周）")
        self.assertNotIn("ピットイン", metrics)

    def test_missing_data_and_html_are_handled(self) -> None:
        self.assertEqual(render_summary(_session(pd.DataFrame())), "")
        empty_session = SimpleNamespace(name="Qualifying")
        self.assertEqual(key_metrics(empty_session), {})

        laps = pd.DataFrame({
            "DriverNumber": ["7"],
            "Driver": ["<ALT>"],
            "LapNumber": [4],
            "LapTime": pd.to_timedelta([92.123], unit="s"),
            "Deleted": [False],
        })
        html = render_summary(_session(laps))
        self.assertIn('<aside class="metrics" id="key-metrics"', html)
        self.assertIn("&lt;ALT&gt;（#7） 1:32.123（4周目）", html)
        self.assertNotIn("<ALT>", html)

    def test_numeric_seconds_and_missing_pit_times_are_handled_explicitly(self) -> None:
        laps = pd.DataFrame({
            "DriverNumber": ["1", "2"],
            "Driver": ["VER", "NOR"],
            "LapNumber": [1, 2],
            "LapTime": [90.5, 88.25],
            "Deleted": [False, ""],
            "PitInTime": [pd.NaT, pd.NaT],
        })
        metrics = key_metrics(_session(laps))
        self.assertEqual(metrics["最速ラップ"], "VER（#1） 1:30.500（1周目）")
        self.assertEqual(metrics["タイム記録"], "1 / 2 周（削除未判定 1 周）")
        self.assertNotIn("ピットイン", metrics)

    @patch("f1_explorer.visualizations.report._plotly_js", return_value="")
    def test_summary_only_appears_for_loaded_sessions(self, _runtime) -> None:
        with patch("f1_explorer.visualizations.report.render_summary", return_value="<aside>metrics</aside>") as summary:
            with TemporaryDirectory() as temporary:
                session = _session(pd.DataFrame({
                    "DriverNumber": ["1"], "Driver": ["VER"], "LapNumber": [1],
                    "LapTime": pd.to_timedelta([90.0], unit="s"), "Deleted": [False],
                }))
                report = SessionReport(session, Path(temporary))
                self.assertNotIn("<aside>metrics</aside>", report.write().read_text())
                summary.assert_not_called()
                report.loaded_at = datetime.now(timezone.utc)
                self.assertIn("<aside>metrics</aside>", report.write().read_text())
                summary.assert_called_once_with(session)


if __name__ == "__main__":
    unittest.main()
