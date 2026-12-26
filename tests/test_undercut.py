"""Tests for undercut/overcut verification (R-21)."""

from __future__ import annotations

from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

import pandas as pd
from fastf1.core import Laps

from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.race_metrics import gap_observations_all
from f1_explorer.visualizations.race_pace import classify_laps, traffic_flags
from f1_explorer.visualizations.race_undercut import execute as race_execute
from f1_explorer.visualizations.report import SessionReport
from f1_explorer.visualizations.undercut import (
    build_undercut_figure, compute_undercut_analysis, extract_pit_stops,
)
from f1_explorer.visualizations.undercut_report import undercut_details


def _row(
        number: int, lap: int, start: float, end: float, duration: float, *,
        compound: str = "SOFT", stint: int = 1,
        pit_in: float | None = None, pit_out: float | None = None,
        status: str = "1",
) -> dict:
    return {
        "DriverNumber": str(number),
        "Driver": f"D{number}",
        "Team": "Team",
        "LapNumber": lap,
        "LapTime": pd.Timedelta(seconds=duration),
        "LapStartTime": pd.Timedelta(seconds=start),
        "Time": pd.Timedelta(seconds=end),
        "Position": number,
        "Compound": compound,
        "Stint": stint,
        "FreshTyre": True,
        "TyreLife": lap,
        "PitInTime": pd.NaT if pit_in is None else pd.Timedelta(seconds=pit_in),
        "PitOutTime": pd.NaT if pit_out is None else pd.Timedelta(seconds=pit_out),
        "Deleted": False,
        "IsAccurate": True,
        "TrackStatus": status,
    }


def _build_laps(
        stops: dict[int, list[tuple[int, float, float, float]]],
        *,
        max_lap: int = 10,
        offsets: dict[int, float] | None = None,
        lap_times: dict[int, float] | None = None,
        status: dict[tuple[int, int], str] | None = None,
) -> Laps:
    """Build internally consistent lap rows from each car's pit schedules.

    ``stops`` maps a driver number to ``(in_lap, in_drive, pit_lane, out_drive)``
    tuples.  The lap crossing falls halfway through the pit lane so the pit
    segment is split across the in-lap and out-lap crossings.
    """
    offsets = offsets or {}
    lap_times = lap_times or {}
    status = status or {}
    rows: list[dict] = []
    for number, schedule in stops.items():
        pit_by_in = {item[0]: item for item in schedule}
        normal = lap_times.get(number, 90.0)
        lap = 1
        previous = offsets.get(number, 0.0)
        while lap <= max_lap:
            stop = pit_by_in.get(lap)
            if stop is not None:
                _, in_drive, pit_lane, out_drive = stop
                pit_in = previous + in_drive
                pit_out = pit_in + pit_lane
                current = pit_in + pit_lane / 2
                after = pit_out + out_drive
                rows.append(_row(
                    number, lap, previous, current, current - previous,
                    compound="SOFT", stint=1, pit_in=pit_in,
                    status=status.get((number, lap), "1"),
                ))
                rows.append(_row(
                    number, lap + 1, pit_out, after, after - current,
                    compound="MEDIUM", stint=2, pit_out=pit_out,
                    status=status.get((number, lap + 1), "1"),
                ))
                previous = after
                lap += 2
                continue
            current = previous + normal
            rows.append(_row(
                number, lap, previous, current, normal,
                compound="SOFT" if lap < min(pit_by_in, default=max_lap + 1) else "MEDIUM",
                stint=1 if lap < min(pit_by_in, default=max_lap + 1) else 2,
                status=status.get((number, lap), "1"),
            ))
            previous = current
            lap += 1
    return Laps(pd.DataFrame(rows))


def _analysis(laps: Laps, ranks: dict[str, int] | None = None):
    driver_laps = make_driver_laps_set(laps)
    records = classify_laps(laps)
    traffic = traffic_flags(records, gap_observations_all(driver_laps, ahead=True))
    return compute_undercut_analysis(
        laps, driver_laps, traffic, ranks or {"1": 1, "2": 2},
    )


class PitStopExtractionTest(unittest.TestCase):
    def test_matches_consecutive_laps_and_ignores_invalid_order(self) -> None:
        laps = _build_laps({1: [(4, 89.0, 20.0, 91.0)]})
        stops = extract_pit_stops(laps)
        self.assertEqual(len(stops), 1)
        self.assertEqual((stops[0].in_lap, stops[0].out_lap), (4, 5))
        self.assertTrue(isclose(stops[0].pit_lane, 20.0))
        self.assertEqual((stops[0].old_compound, stops[0].new_compound), ("SOFT", "MEDIUM"))
        self.assertEqual(stops[0].label, "4（SOFT→MEDIUM）")

        frame = laps.copy()
        frame.loc[frame["LapNumber"] == 5, "LapStartTime"] = pd.Timedelta(seconds=9999)
        self.assertEqual(extract_pit_stops(frame), [])


class UndercutCalculationTest(unittest.TestCase):
    def test_phase_deltas_partition_net_change_without_overlap(self) -> None:
        # A pits first (in 5), B follows (in 6).  A's in-lap is 1 s quicker
        # than B's old-tyre lap, making A gain exactly 1.000 s overall.
        laps = _build_laps(
            {1: [(5, 89.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
            offsets={1: 3.0},
        )
        analysis = _analysis(laps)
        self.assertEqual(analysis.exclusions, ())
        candidates = analysis.variants[-1].candidates
        self.assertEqual(len(candidates), 1)
        item = candidates[0]
        self.assertEqual((item.driver_a, item.driver_b, item.stop_gap), (1, 2, 1))
        self.assertTrue(isclose(item.base_gap, 3.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.post_gap, 2.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.net_change, -1.0, abs_tol=1e-9))
        self.assertEqual(item.verdict, "A前進（アンダーカット）")
        self.assertTrue(isclose(item.phase_deltas["in_lap"], -1.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.phase_deltas["pit_lane"], 0.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.phase_deltas["out_lap"], 0.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.phase_deltas["old_tyre"], -90.0, abs_tol=1e-9))
        self.assertTrue(isclose(item.phase_deltas["new_tyre"], 90.0, abs_tol=1e-9))
        self.assertTrue(isclose(sum(item.phase_deltas.values()), item.net_change, abs_tol=1e-9))

    def test_overcut_when_later_pitter_gains_while_earlier_car_is_on_new_tyres(self) -> None:
        # A stops on lap 4 and runs new tyres while B continues 1 s/lap
        # quicker on old tyres until its own stop on lap 8.
        laps = _build_laps(
            {1: [(4, 90.0, 20.0, 90.0)], 2: [(8, 90.0, 20.0, 90.0)]},
            max_lap=10,
            offsets={2: 3.0},  # B starts 3 s behind, so lap 3 gap is 0.000 s
            lap_times={2: 89.0},
        )
        analysis = _analysis(laps)
        item = analysis.variants[-1].candidates[0]
        self.assertEqual(item.verdict, "B前進（オーバーカット）")
        self.assertGreater(item.net_change, 2.0)
        self.assertTrue(isclose(sum(item.phase_deltas.values()), item.net_change, abs_tol=1e-9))
        self.assertGreater(item.phase_deltas["new_tyre"], 0.0)
        self.assertLess(item.phase_deltas["old_tyre"], 0.0)

    def test_sc_and_traffic_annotations_are_recorded(self) -> None:
        laps = _build_laps(
            {1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
            offsets={1: 0.4},  # A crosses 0.4 s after B on normal laps
            status={(2, 5): "4"},
        )
        frame = laps.copy()
        frame.loc[frame["DriverNumber"] == "1", "Position"] = 2
        frame.loc[frame["DriverNumber"] == "2", "Position"] = 1
        analysis = _analysis(Laps(frame))
        item = analysis.variants[-1].candidates[0]
        self.assertIn("SC", item.note)
        self.assertIn("渋滞", item.note)
        self.assertTrue(any(flags == "safety_car" for _, flags, _ in item.flag_laps))
        self.assertTrue(item.traffic_laps)

    def test_missing_crossing_becomes_exclusion_not_zero(self) -> None:
        laps = _build_laps(
            {1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
        )
        frame = laps.copy()
        frame.loc[(frame["DriverNumber"] == "2") & (frame["LapNumber"] == 4), "Time"] = pd.NaT
        analysis = _analysis(frame)
        self.assertEqual(len(analysis.variants[-1].candidates), 0)
        self.assertEqual(analysis.exclusions[0].reason, "missing_comparison_time")

    def test_invalid_pit_timing_is_not_matched(self) -> None:
        laps = _build_laps(
            {1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
        )
        frame = laps.copy()
        frame.loc[(frame["DriverNumber"] == "1") & (frame["LapNumber"] == 5), "PitInTime"] = \
            pd.Timedelta(seconds=9999)
        self.assertEqual([stop.driver_number for stop in extract_pit_stops(frame)], [2])
        analysis = _analysis(frame)
        self.assertEqual(analysis.variants[-1].candidates, ())

    def test_invalid_pit_timing_becomes_exclusion(self) -> None:
        laps = _build_laps(
            {1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
        )
        frame = laps.copy()
        # Keep R-09's PitInTime <= LapStartTime <= PitOutTime, but place the
        # out-lap crossing before PitOutTime so segment timing is impossible.
        frame.loc[(frame["DriverNumber"] == "1") & (frame["LapNumber"] == 6), "Time"] = \
            pd.Timedelta(seconds=400)
        analysis = _analysis(frame)
        self.assertEqual(len(analysis.variants[-1].candidates), 0)
        self.assertEqual(analysis.exclusions[0].reason, "invalid_pit_timing")

    def test_variants_filter_by_stop_gap(self) -> None:
        laps = _build_laps(
            {1: [(4, 90.0, 20.0, 90.0)], 2: [(8, 90.0, 20.0, 90.0)]},
            max_lap=12,
        )
        analysis = _analysis(laps)
        self.assertEqual([len(variant.candidates) for variant in analysis.variants], [0, 1, 1])
        self.assertEqual(analysis.variants[-1].candidates[0].stop_gap, 4)


class UndercutFigureTest(unittest.TestCase):
    def test_figure_columns_variants_and_escaped_evidence(self) -> None:
        laps = _build_laps(
            {1: [(5, 89.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
            offsets={1: 3.0},
            status={(2, 5): "4"},
        )
        analysis = _analysis(laps)
        figure = build_undercut_figure(analysis)
        self.assertEqual(len(figure.data[0].header.values), 15)
        self.assertEqual(figure.data[0].cells.values[12], ["-1.000"])
        self.assertEqual(len(figure.layout.updatemenus[0].buttons), 3)
        self.assertEqual(figure.layout.meta["f1ExplorerKind"], "undercut")
        detail = undercut_details(figure.layout.meta)
        self.assertIn("<details class='undercut-details'>", detail)
        self.assertIn("正味ピットロスや停止作業時間ではありません", detail)
        self.assertIn("5: SC", detail)
        self.assertIn("SC 1周", detail)

    def test_exclusions_are_rendered_in_escaped_details(self) -> None:
        laps = _build_laps(
            {1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
        )
        frame = laps.copy()
        frame.loc[(frame["DriverNumber"] == "2") & (frame["LapNumber"] == 4), "Time"] = pd.NaT
        frame["Driver"] = frame["Driver"].map(lambda value: "<D>")
        figure = build_undercut_figure(_analysis(frame))
        detail = undercut_details(figure.layout.meta)
        self.assertIn("計測できなかった候補", detail)
        self.assertIn("missing_comparison_time", detail)
        self.assertNotIn("<D>", detail)
        self.assertIn("&lt;D&gt;", detail)

    def test_evidence_is_html_escaped(self) -> None:
        laps = _build_laps({1: [(5, 90.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]})
        frame = laps.copy()
        frame["Driver"] = frame["Driver"].map(lambda value: "<D>")
        analysis = _analysis(frame)
        figure = build_undercut_figure(analysis)
        detail = undercut_details(figure.layout.meta)
        self.assertNotIn("<D>", detail)
        self.assertIn("&lt;D&gt;", detail)


class UndercutExecuteTest(unittest.TestCase):
    def test_execute_registers_r21_card_and_skips_empty_laps(self) -> None:
        session = SimpleNamespace(
            name="Race",
            event=SimpleNamespace(year=2026, RoundNumber=1, Location="Test"),
            laps=_build_laps(
                {1: [(5, 89.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.0)]},
                offsets={1: 3.0},
            ),
        )
        with TemporaryDirectory() as temporary:
            report = SessionReport(session, Path(temporary))
            log = MagicMock()
            with report:
                race_execute(session, log, temporary)
            html = report.write(scan_existing=False).read_text()
            self.assertIn('<span id="r-21"', html)
            self.assertIn("[R-21] ピット停止前後の相対差と区間の内訳", html)
            self.assertIn("<details class='undercut-details'>", html)
            self.assertFalse(any(path.suffix == ".png" for path in report.written_output_paths()))

            empty = SimpleNamespace(laps=_build_laps({}, max_lap=3))
            empty_report = SessionReport(session, Path(temporary))
            with empty_report:
                race_execute(empty, log, temporary)
            html = empty_report.write(scan_existing=False).read_text()
            self.assertNotIn('<span id="r-21"', html)
