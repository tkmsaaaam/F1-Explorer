"""Tests for per-stint pace change against tyre usage (P-32 / R-20)."""

from __future__ import annotations

from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

import pandas as pd
from fastf1.core import Laps

from f1_explorer.visualizations.long_runs import (
    build_practice_trend_analysis, execute_tire_pace_trend,
)
from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.race_metrics import gap_observations_all
from f1_explorer.visualizations.race_pace import classify_laps, traffic_flags
from f1_explorer.visualizations.race_tire_trend import (
    compute_race_trend_analysis, execute as race_execute,
)
from f1_explorer.visualizations.report import SessionReport
from f1_explorer.visualizations.tire_pace_trend import (
    TrendAnalysis, TrendExclusion, TrendRow, TrendTable, TrendPoint,
    build_trend_figure, fit_linear_trend,
)
from f1_explorer.visualizations.tire_pace_trend_report import trend_details


def _practice_laps(rows: list[dict]) -> Laps:
    columns = {
        "DriverNumber": "1", "Driver": "D1", "Team": "Team", "Stint": 1,
        "LapNumber": 1, "LapTime": 90.0, "TyreLife": 1, "Compound": "SOFT",
        "Deleted": False, "IsAccurate": True, "PitInTime": pd.NaT,
        "PitOutTime": pd.NaT, "TrackStatus": "1",
    }
    frame = pd.DataFrame([{**columns, **row} for row in rows], columns=list(columns))
    frame["LapTime"] = pd.to_timedelta(frame["LapTime"], unit="s", errors="coerce")
    return Laps(frame)


_DEFAULT_LIFE = object()


def _race_row(
    number: int, lap: int | float, seconds: float | None, *,
    name: str | None = None, stint: int = 1, compound: str = "SOFT",
    tyre_life: float | None | object = _DEFAULT_LIFE, at: float | None = None,
    position: int | None = None, pit_in: bool = False, deleted: bool = False,
    accurate: bool = True, track_status: str = "1",
) -> dict:
    return {
        "DriverNumber": str(number),
        "Driver": name if name is not None else f"D{number}",
        "Team": "Team",
        "LapNumber": lap,
        "LapTime": None if seconds is None else pd.Timedelta(seconds=seconds),
        "Stint": stint,
        "Compound": compound,
        "FreshTyre": True,
        "TyreLife": lap if tyre_life is _DEFAULT_LIFE else tyre_life,
        "Time": None if at is None else pd.Timedelta(seconds=at),
        "Position": position,
        "PitInTime": pd.Timedelta(seconds=at or 0) if pit_in else pd.NaT,
        "PitOutTime": pd.NaT,
        "Deleted": deleted,
        "IsAccurate": accurate,
        "TrackStatus": track_status,
    }


def _race_laps(rows: list[dict]) -> Laps:
    return Laps(pd.DataFrame(rows))


def _race_analysis(rows: list[dict]) -> TrendAnalysis:
    laps = _race_laps(rows)
    records = classify_laps(laps)
    traffic = traffic_flags(records, gap_observations_all(make_driver_laps_set(laps), ahead=True))
    return compute_race_trend_analysis(records, traffic, {"1": 1, "2": 2})


class FitLinearTrendTest(unittest.TestCase):
    def test_exact_slope_and_confidence_interval_for_noiseless_line(self) -> None:
        points = [TrendPoint(index, index, 90.0 + 0.05 * index) for index in range(1, 6)]
        trend = fit_linear_trend(points)
        self.assertIsNotNone(trend)
        assert trend is not None
        self.assertEqual(trend.samples, 5)
        self.assertTrue(isclose(trend.slope, 0.05, abs_tol=1e-12))
        self.assertTrue(isclose(trend.ci_low, 0.05, abs_tol=1e-12))
        self.assertTrue(isclose(trend.ci_high, 0.05, abs_tol=1e-12))

    def test_negative_slope_and_wider_interval_with_few_samples(self) -> None:
        points = [
            TrendPoint(1, 1, 92.0), TrendPoint(2, 2, 91.0), TrendPoint(3, 3, 89.0),
        ]
        trend = fit_linear_trend(points)
        assert trend is not None
        self.assertEqual(trend.samples, 3)
        self.assertTrue(isclose(trend.slope, -1.5, abs_tol=1e-12))
        self.assertLess(trend.ci_low, -1.5)
        self.assertGreater(trend.ci_high, -1.5)
        # df = 1 uses t = 12.706, so the interval is much wider than the slope.
        self.assertGreater(trend.ci_high - trend.ci_low, 7.0)

    def test_insufficient_or_constant_age_returns_none(self) -> None:
        self.assertIsNone(fit_linear_trend([TrendPoint(1, 1, 91.0), TrendPoint(2, 2, 92.0)]))
        self.assertIsNone(fit_linear_trend([
            TrendPoint(1, 2, 91.0), TrendPoint(2, 2, 92.0), TrendPoint(3, 2, 93.0),
        ]))
        self.assertIsNone(fit_linear_trend([]))

    def test_nonfinite_samples_are_ignored_not_zeroed(self) -> None:
        points = [
            TrendPoint(1, float("nan"), 90.0),
            TrendPoint(2, 1, 90.0), TrendPoint(3, 2, 91.0),
            TrendPoint(4, 3, 92.0), TrendPoint(5, float("inf"), 93.0),
        ]
        trend = fit_linear_trend(points)
        assert trend is not None
        self.assertEqual(trend.samples, 3)
        self.assertTrue(isclose(trend.slope, 1.0, abs_tol=1e-12))


class PracticeTrendTest(unittest.TestCase):
    def test_long_run_trend_uses_selection_and_reports_exclusions(self) -> None:
        rows = [
            {"LapNumber": 10, "LapTime": 90.0, "TyreLife": 1},
            {"LapNumber": 11, "LapTime": 90.1, "TyreLife": 2},
            {"LapNumber": 12, "LapTime": 90.2, "TyreLife": 3},
            {"LapNumber": 13, "LapTime": 90.3, "TyreLife": 4},
            {"LapNumber": 14, "LapTime": 90.4, "TyreLife": None},
            {"LapNumber": 15, "LapTime": 90.5, "TyreLife": 6, "Deleted": True},
        ]
        analysis = build_practice_trend_analysis(SimpleNamespace(laps=_practice_laps(rows)))
        self.assertEqual([table.label for table in analysis.tables], ["P-07 SOFT"])
        table = analysis.tables[0]
        self.assertEqual(len(table.rows), 1)
        row = table.rows[0]
        self.assertEqual(row.lap_range, (10, 14))
        assert row.trend is not None
        self.assertEqual(row.trend.samples, 4)
        self.assertTrue(isclose(row.trend.slope, 0.1, abs_tol=1e-9))
        self.assertEqual(row.excluded_count, 1)
        self.assertEqual(
            [(item.lap_number, item.reasons) for item in table.exclusions],
            [(14, ("missing_tyre_age",)), (15, ("deleted",))],
        )

    def test_missing_compound_column_returns_no_tables(self) -> None:
        analysis = build_practice_trend_analysis(SimpleNamespace(laps=pd.DataFrame({"LapTime": [90.0]})))
        self.assertEqual(analysis.tables, ())

    def test_execute_registers_p32_card_and_skips_empty_laps(self) -> None:
        session = SimpleNamespace(
            name="Practice 1",
            event=SimpleNamespace(year=2026, RoundNumber=1, Location="Test"),
            laps=_practice_laps([
                {"LapNumber": lap, "LapTime": 90.0 + lap * 0.05, "TyreLife": lap}
                for lap in range(1, 7)
            ]),
        )
        with TemporaryDirectory() as temporary:
            report = SessionReport(session, Path(temporary))
            log = MagicMock()
            with report:
                execute_tire_pace_trend(session, log, output_dir=temporary)
            html = report.write(scan_existing=False).read_text()
            self.assertIn('<span id="p-32"', html)
            self.assertIn("[P-32] スティント別のタイヤ使用に伴うペース変化", html)
            self.assertIn("<details class='tire-pace-trend-details'>", html)
            self.assertFalse(any(path.suffix == ".png" for path in report.written_output_paths()))

            empty = SimpleNamespace(laps=_practice_laps([]))
            empty_report = SessionReport(session, Path(temporary))
            with empty_report:
                execute_tire_pace_trend(empty, log, output_dir=temporary)
            html = empty_report.write(scan_existing=False).read_text()
            self.assertNotIn('<span id="p-32"', html)


class RaceTrendTest(unittest.TestCase):
    def test_base_exclusions_and_missing_tyre_life_are_preserved(self) -> None:
        analysis = _race_analysis([
            _race_row(1, 1, 100.0, at=100.0, position=1),
            _race_row(1, 2, 92.0, at=192.0, position=1),
            _race_row(1, 3, 92.2, at=284.2, position=1),
            _race_row(1, 4, 92.4, at=376.6, position=1, tyre_life=None),
            _race_row(1, 5, 92.6, at=469.2, position=1),
            _race_row(2, 1, 100.5, at=100.5, position=2),
            _race_row(2, 2, 92.5, at=193.0, position=2),
            _race_row(2, 3, 92.7, at=285.7, position=2),
            _race_row(2, 4, 92.9, at=378.6, position=2),
            _race_row(2, 5, 93.1, at=471.7, position=2),
        ])
        self.assertEqual([table.label for table in analysis.tables],
                         ["基本除外のみ", "基本除外＋トラフィック推定除外"])
        base, filtered = analysis.tables
        self.assertEqual([item.reasons for item in base.exclusions],
                         [("start",), ("missing_tyre_age",), ("start",)])
        self.assertEqual(base.rows[0].trend.samples, 3)
        self.assertEqual(base.rows[0].excluded_count, 2)
        self.assertEqual(base.rows[0].trend, filtered.rows[0].trend)
        self.assertTrue(isclose(base.rows[0].trend.slope, 0.2, abs_tol=1e-9))

    def test_traffic_variant_excludes_close_following_laps(self) -> None:
        analysis = _race_analysis([
            _race_row(1, lap, 90.0, at=lap * 90.0, position=1)
            for lap in range(1, 6)
        ] + [
            _race_row(2, lap, 90.4, at=lap * 90.0 + 0.4, position=2)
            for lap in range(1, 6)
        ])
        base, filtered = analysis.tables
        self.assertEqual(base.rows[1].trend.samples, 4)  # lap 1 excluded as start
        self.assertIsNone(filtered.rows[1].trend)        # all remaining laps in traffic
        self.assertEqual(filtered.rows[1].excluded_count, 5)
        self.assertIn(("traffic",), [item.reasons for item in filtered.exclusions])
        self.assertNotIn(("start", "traffic"), [item.reasons for item in filtered.exclusions])

    def test_flag_and_pit_exclusions_change_samples(self) -> None:
        analysis = _race_analysis([
            _race_row(1, 1, 92.0, at=92.0, position=1),
            _race_row(1, 2, 92.1, at=184.1, position=1, pit_in=True),
            _race_row(1, 3, 92.2, at=276.3, position=1, track_status="4"),
            _race_row(1, 4, 92.3, at=368.6, position=1, deleted=True),
            _race_row(1, 5, 92.4, at=461.0, position=1),
        ])
        base = analysis.tables[0]
        self.assertIsNone(base.rows[0].trend)
        self.assertEqual(
            set(item.reasons for item in base.exclusions),
            {("start",), ("pit",), ("safety_car",), ("deleted",)},
        )

    def test_execute_registers_r20_card_and_skips_empty_laps(self) -> None:
        session = SimpleNamespace(
            name="Race",
            event=SimpleNamespace(year=2026, RoundNumber=1, Location="Test"),
            laps=_race_laps([
                _race_row(1, lap, 90.0 + lap * 0.02, at=lap * 90.0, position=1)
                for lap in range(1, 7)
            ]),
        )
        with TemporaryDirectory() as temporary:
            report = SessionReport(session, Path(temporary))
            log = MagicMock()
            with report:
                race_execute(session, log, temporary)
            html = report.write(scan_existing=False).read_text()
            self.assertIn('<span id="r-20"', html)
            self.assertIn("[R-20] スティント別のタイヤ使用に伴うペース変化", html)
            self.assertIn("<details class='tire-pace-trend-details'>", html)
            self.assertFalse(any(path.suffix == ".png" for path in report.written_output_paths()))

            empty = SimpleNamespace(laps=_race_laps([_race_row(1, 1, None)]))
            empty_report = SessionReport(session, Path(temporary))
            with empty_report:
                race_execute(empty, log, temporary)
            html = empty_report.write(scan_existing=False).read_text()
            self.assertNotIn('<span id="r-20"', html)


class TrendFigureTest(unittest.TestCase):
    def test_figure_columns_variants_and_escaped_evidence(self) -> None:
        trend = fit_linear_trend([TrendPoint(1, 1, 90.0), TrendPoint(2, 2, 90.1), TrendPoint(3, 3, 90.2)])
        assert trend is not None
        row = TrendRow(1, "<VER>", 1, "SOFT", (1, 3), trend, 1)
        exclusion = TrendExclusion(1, "<VER>", 1, "SOFT", 4, ("pit",))
        analysis = TrendAnalysis("race", (
            TrendTable("基本除外のみ", (row,), (exclusion,)),
            TrendTable("トラフィック除外あり", (row,), (exclusion,)),
        ))
        figure = build_trend_figure(analysis)
        self.assertEqual(len(figure.data[0].header.values), 8)
        self.assertEqual(figure.data[0].cells.values[4], ["3"])
        self.assertEqual(figure.data[0].cells.values[5], ["+0.100"])
        self.assertEqual(figure.data[0].cells.values[7], ["1"])
        menu = figure.layout.updatemenus[0]
        self.assertEqual(menu.direction, "down")  # long labels do not fit side by side
        self.assertEqual([button.args[1] for button in menu.buttons],
                         [{"updatemenus[0].active": 0}, {"updatemenus[0].active": 1}])
        html = trend_details(figure.layout.meta)
        self.assertIn("燃料消費・路面変化・トラフィックは補正しない", html)
        self.assertIn("&lt;VER&gt;", html)
        self.assertIn("ピットイン／アウト [pit]", html)
        self.assertNotIn("<VER>", html)
