"""Tests for the any-two-car gap and event overlay card (R-19)."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd
import plotly.graph_objects as go

from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.domain.lap import Lap
from f1_explorer.visualizations.domain.tyre import Tyre
from f1_explorer.visualizations.race_metrics import pair_gap_observations, status_reasons
import f1_explorer.visualizations.race_pair_gap as pair_gap_module
from f1_explorer.visualizations.race_pair_gap import (
    EVENT_KINDS,
    build_pair_gap_figure,
    execute,
    pair_events,
    pair_key,
    position_reversals,
    status_spans,
)
from f1_explorer.visualizations.race_pair_gap_report import pair_gap_details
from f1_explorer.visualizations.report import SessionReport


def _row(
    number: int,
    lap: int | float,
    at: float | None,
    *,
    name: str | None = None,
    position: int | None = None,
    compound: str | None = "SOFT",
    stint: int | float = 1,
    lap_time: float | None = 90.0,
    pit_in: object = pd.NaT,
    pit_out: object = pd.NaT,
    lap_start: float | None = None,
) -> dict:
    return {
        "DriverNumber": str(number),
        "Driver": name if name is not None else f"D{number}",
        "Team": "Team",
        "LapNumber": lap,
        "LapTime": None if lap_time is None else pd.Timedelta(seconds=lap_time),
        "Time": None if at is None else pd.Timedelta(seconds=at),
        "LapStartTime": None if lap_start is None else pd.Timedelta(seconds=lap_start),
        "Position": position,
        "Compound": compound,
        "Stint": stint,
        "PitInTime": pit_in,
        "PitOutTime": pit_out,
    }


def _laps(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _driver_laps(rows: list[dict]) -> list[DriverLaps]:
    drivers: dict[int, Driver] = {}
    laps: dict[int, dict[int, Lap]] = {}
    for row in rows:
        number = int(row["DriverNumber"])
        drivers.setdefault(number, Driver(number, row["Driver"], row["Team"]))
        laps.setdefault(number, {})[int(row["LapNumber"])] = Lap(
            None if row["LapTime"] is None or pd.isna(row["LapTime"])
            else row["LapTime"].total_seconds(),
            None if row["Time"] is None or pd.isna(row["Time"]) else row["Time"],
            row["Position"],
            not (row["PitOutTime"] is None or pd.isna(row["PitOutTime"])),
            Tyre(row["Compound"], True),
        )
    return [DriverLaps(drivers[number], laps[number]) for number in sorted(drivers)]


class PairGapCalculationTest(unittest.TestCase):
    def test_signed_same_lap_crossing_difference_and_missing_reasons(self) -> None:
        rows = [
            _row(1, 1, 100.0, name="VER", position=1),
            _row(1, 2, 190.0, name="VER", position=1),
            _row(1, 3, 280.0, name="VER", position=1),
            _row(2, 1, 102.5, name="NOR", position=2),
            _row(2, 2, None, name="NOR", position=2),
            _row(2, 4, 460.0, name="NOR", position=2),
        ]
        a, b = _driver_laps(rows)
        observations = pair_gap_observations(a, b)
        self.assertEqual([item.lap_number for item in observations], [1, 2, 3, 4])
        self.assertEqual(observations[0].seconds, -2.5)  # A crossed earlier: A ahead
        self.assertEqual(observations[0].comparison_number, 2)
        self.assertIsNone(observations[0].reason)
        self.assertIsNone(observations[1].seconds)
        self.assertEqual(observations[1].reason, "missing_comparison_time")
        self.assertIsNone(observations[2].seconds)
        self.assertEqual(observations[2].reason, "missing_comparison")
        self.assertIsNone(observations[3].seconds)
        self.assertEqual(observations[3].reason, "missing_own_record")

    def test_positive_gap_means_a_crossed_later(self) -> None:
        a, b = _driver_laps([_row(1, 1, 101.0), _row(2, 1, 100.0)])
        self.assertEqual(pair_gap_observations(a, b)[0].seconds, 1.0)

    def test_position_reversal_requires_consecutive_valid_ranks(self) -> None:
        rows = [
            _row(1, 1, 100.0, position=1),
            _row(1, 2, 190.0, position=2),
            _row(1, 3, 280.0, position=1),
            _row(1, 4, 370.0, position=None),
            _row(1, 5, 460.0, position=1),
            _row(2, 1, 101.0, position=2),
            _row(2, 2, 191.0, position=1),
            _row(2, 3, 281.0, position=2),
            _row(2, 4, 371.0, position=1),
            _row(2, 5, 461.0, position=2),
        ]
        a, b = _driver_laps(rows)
        reversals = position_reversals(a, b)
        self.assertEqual([item.lap_number for item in reversals], [2, 3])
        self.assertEqual(reversals[0].detail, "D1先行→D2先行")
        self.assertEqual(reversals[1].detail, "D2先行→D1先行")

    def test_pit_tyre_change_and_penalty_events(self) -> None:
        rows = [
            _row(1, 1, 100.0, position=1),
            _row(1, 2, 190.0, position=1, pit_in=pd.Timedelta(seconds=185), compound="SOFT", stint=1),
            _row(1, 3, 280.0, position=1, pit_out=pd.Timedelta(seconds=275), compound="MEDIUM", stint=2),
            _row(2, 1, 101.0, position=2),
            _row(2, 2, 191.0, position=2),
            _row(2, 3, 281.0, position=2),
        ]
        messages = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=200), pd.Timedelta(seconds=270),
                     pd.Timedelta(seconds=210), pd.Timedelta(seconds=900)],
            "Message": [
                "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 1 (VER)",
                "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 1 (VER)",
                "FIA STEWARDS: NO PENALTY FOR CAR 2 (NOR)",
                "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 1 (VER)",
            ],
        })
        a, b = _driver_laps(rows)
        events = pair_events(a, b, _laps(rows), messages)
        self.assertEqual(
            [(item.lap_number, item.kind, item.driver_number) for item in events],
            [(2, "pit", 1), (3, "penalty", 1), (3, "penalty_served", 1), (3, "pit", 1), (3, "tyre_change", 1)],
        )
        tyre = next(item for item in events if item.kind == "tyre_change")
        self.assertEqual(tyre.detail, "SOFT→MEDIUM / Stint 1→2")
        self.assertEqual(len(pair_gap_module.pair_gap_observations(a, b)), 3)

    def test_penalty_timestamp_uses_session_utc_origin(self) -> None:
        origin = datetime(2026, 9, 6, 12, 0, 0)
        rows = [_row(1, lap, lap * 100.0, position=1) for lap in range(1, 4)] + [
            _row(2, lap, lap * 100.0 + 1, position=2) for lap in range(1, 4)
        ]
        messages = pd.DataFrame({
            "Time": [pd.Timestamp("2026-09-06 12:02:30"), pd.Timestamp("2026-09-06 12:10:00")],
            "RacingNumber": ["1", "2"],
            "Message": ["5 SECOND TIME PENALTY", "5 SECOND TIME PENALTY"],
        })
        a, b = _driver_laps(rows)
        events = pair_events(a, b, _laps(rows), messages, origin=origin)
        self.assertEqual([(item.lap_number, item.driver_number) for item in events], [(2, 1)])
        # Without the UTC origin the wall-clock timestamps cannot be placed on a lap.
        self.assertEqual(pair_events(a, b, _laps(rows), messages), [])

    def test_status_spans_map_sc_vsc_and_red_flags_to_laps(self) -> None:
        rows = [_row(1, lap, lap * 100.0, lap_start=(lap - 1) * 100.0) for lap in range(1, 7)]
        track_status = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=0), pd.Timedelta(seconds=150),
                     pd.Timedelta(seconds=250), pd.Timedelta(seconds=450)],
            "Status": ["4", "1", "6", "3"],
        })
        spans = status_spans(_laps(rows), track_status)
        # Boundary laps are included conservatively when a status changes mid-lap.
        self.assertEqual(
            [(item.kind, item.start_lap, item.end_lap) for item in spans],
            [("safety_car", 1, 2), ("virtual_safety_car", 3, 5), ("red_flag", 5, 6)],
        )

    def test_penalty_uses_penalized_cars_own_crossing_timeline(self) -> None:
        # Leader crosses every 90s; the backmarker every 100s. At t=850s the
        # backmarker's lap 9 crossing (900s) precedes the leader's lap 10 (900s)
        # but is not the penalized car's crossing.
        rows = [_row(1, lap, lap * 90.0, position=1) for lap in range(1, 11)] + [
            _row(2, lap, lap * 100.0, position=2) for lap in range(1, 10)
        ]
        messages = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=850)],
            "Message": ["5 SECOND TIME PENALTY FOR CAR 1 (VER)"],
        })
        a, b = _driver_laps(rows)
        events = pair_events(a, b, _laps(rows), messages)
        self.assertEqual([(item.lap_number, item.driver_number) for item in events], [(10, 1)])

    def test_status_spans_uses_canonical_concatenated_status_reasons(self) -> None:
        rows = [_row(1, lap, lap * 100.0, lap_start=(lap - 1) * 100.0) for lap in range(1, 5)]
        track_status = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=0), pd.Timedelta(seconds=250)],
            "Status": ["671", "1"],
        })
        spans = status_spans(_laps(rows), track_status)
        self.assertEqual(
            [(item.kind, item.start_lap, item.end_lap) for item in spans],
            [("virtual_safety_car", 1, 3)],
        )

    def test_status_spans_ignores_untimed_status_rows(self) -> None:
        rows = [_row(1, lap, lap * 100.0, lap_start=(lap - 1) * 100.0) for lap in range(1, 7)]
        track_status = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=0), None, pd.Timedelta(seconds=250)],
            "Status": ["4", "1", "1"],
        })
        spans = status_spans(_laps(rows), track_status)
        self.assertEqual(
            [(item.kind, item.start_lap, item.end_lap) for item in spans],
            [("safety_car", 1, 3)],
        )

    def test_non_finite_numeric_times_are_treated_as_missing(self) -> None:
        rows = [
            _row(1, 1, 100.0),
            _row(2, 1, 101.0, pit_in=float("inf")),
        ]
        laps = _laps(rows)
        laps["LapStartTime"] = [float("nan"), float("-inf")]
        figure = build_pair_gap_figure(_driver_laps(rows), laps)
        self.assertIsNotNone(figure)
        self.assertEqual(list(figure.data[0].y), [-1.0])

    def test_status_reasons_is_shared_with_pace_classification(self) -> None:
        self.assertEqual(status_reasons("461"), ("safety_car", "virtual_safety_car"))
        self.assertEqual(status_reasons("12"), ("yellow_flag",))
        self.assertEqual(status_reasons(None), ())
        for name in pair_gap_module.__all__:
            self.assertTrue(hasattr(pair_gap_module, name), name)
        self.assertEqual(pair_key(2, 1), pair_key(1, 2))


class PairGapFigureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            _row(1, 1, 100.0, name="VER", position=1),
            _row(1, 2, 190.0, name="VER", position=2, pit_in=pd.Timedelta(seconds=185)),
            _row(1, 3, 280.0, name="VER", position=1, pit_out=pd.Timedelta(seconds=275),
                 compound="MEDIUM", stint=2),
            _row(2, 1, 101.0, name="NOR", position=2),
            _row(2, 2, 191.0, name="NOR", position=1),
            _row(2, 3, 281.0, name="NOR", position=2),
            _row(3, 1, 105.0, name="LEC", position=3),
        ]
        self.laps = _laps(self.rows)
        self.drivers = _driver_laps(self.rows)
        self.track_status = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=0), pd.Timedelta(seconds=150)],
            "Status": ["4", "1"],
        })
        self.messages = pd.DataFrame({
            "Time": [pd.Timedelta(seconds=200)],
            "Message": ["5 SECOND TIME PENALTY FOR CAR 1 (VER)"],
        })

    def test_figure_carries_pair_data_menus_events_and_shapes(self) -> None:
        figure = build_pair_gap_figure(
            self.drivers, self.laps, self.messages, self.track_status,
            origin=datetime(2026, 1, 1, 0, 0, 0),
        )
        assert figure is not None
        self.assertEqual(len(figure.data), 1 + len(EVENT_KINDS) + 1)
        self.assertEqual(list(figure.data[0].y), [-1.0, -1.0, -1.0])
        meta = figure.layout.meta["pairGap"]
        self.assertEqual(meta["initialA"], 1)
        self.assertEqual(meta["initialB"], 2)
        self.assertEqual(meta["driverLabels"], ["VER (1)", "NOR (2)", "LEC (3)"])
        self.assertEqual(meta["statusSpans"], [{"kind": "safety_car", "start": 1, "end": 2}])
        self.assertEqual(len(meta["events"]), 3)  # unordered pairs of three drivers
        events = meta["events"]["1-2"]
        self.assertTrue(any(item["kind"] == "position_reversal" and item["lap"] == 2 for item in events))
        self.assertTrue(any(item["kind"] == "penalty" and item["driver"] == 1 for item in events))
        self.assertTrue(any(item["kind"] == "tyre_change" and item["lap"] == 3 for item in events))
        self.assertEqual(len(meta["pairs"]), 6)  # ordered pairs of three drivers
        self.assertEqual(meta["pairs"]["1,2"]["traces"][0]["y"], [-1.0, -1.0, -1.0])
        self.assertEqual(meta["pairs"]["2,1"]["traces"][0]["y"], [1.0, 1.0, 1.0])
        self.assertEqual(
            meta["pairs"]["3,2"]["traces"][-1]["customdata"],
            [["missing_own_record"], ["missing_own_record"]],
        )
        self.assertLessEqual(meta["pairs"]["1,2"]["layout"]["yaxis.range"][0], 0)
        self.assertGreaterEqual(meta["pairs"]["1,2"]["layout"]["yaxis.range"][1], 0)

        menus = figure.layout.updatemenus
        self.assertEqual(len(menus), 2)
        self.assertEqual(len(menus[0].buttons), 3)
        self.assertEqual(len(menus[1].buttons), 3)
        self.assertEqual(menus[0].buttons[2].label, "LEC (3)")
        self.assertEqual(list(menus[0].buttons[2].args), [{"menu": 0, "driver": 3}])
        self.assertEqual(list(menus[1].buttons[0].args), [{"menu": 1, "driver": 1}])
        self.assertEqual(len(figure.layout.shapes), 1)

    def test_figure_skips_session_without_crossing_times(self) -> None:
        rows = [_row(1, 1, None), _row(2, 1, None)]
        self.assertIsNone(build_pair_gap_figure(_driver_laps(rows), _laps(rows)))

    def test_missing_markers_and_details_are_escaped(self) -> None:
        figure = build_pair_gap_figure(self.drivers, self.laps)
        assert figure is not None
        missing = figure.data[-1]
        self.assertEqual(list(missing.x), [])
        details = pair_gap_details(figure.layout.meta)
        self.assertIn("<details class='pair-gap-details'>", details)
        self.assertIn("順位逆転", details)
        self.assertIn("missing_comparison", details)
        self.assertIn("SC", details)

        figure.layout.meta["pairGap"]["events"]["1-2"].append({
            "lap": 2, "kind": "penalty", "driver": 1, "detail": "<script>alert(1)</script>",
        })
        escaped = pair_gap_details(figure.layout.meta)
        self.assertNotIn("<script>", escaped)
        self.assertIn("&lt;script&gt;", escaped)

    @patch("f1_explorer.visualizations.race_pair_gap.make_driver_laps_set", return_value=None)
    def test_execute_registers_card_and_skips_single_driver(self, make_driver_laps) -> None:
        make_driver_laps.return_value = self.drivers
        session = SimpleNamespace(
            name="Race",
            event=SimpleNamespace(year=2026, RoundNumber=1, Location="GP"),
            laps=self.laps,
            results=pd.DataFrame({"DriverNumber": ["1", "2", "3"], "Position": [1, 2, 3]}),
            race_control_messages=self.messages,
            track_status=self.track_status,
            t0_date=None,
        )
        with TemporaryDirectory() as temporary:
            with SessionReport(session, temporary) as report:
                execute(session, MagicMock(), temporary)
                items = list(report._items.values())
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].spec_key, "pair gap")
            figure = json.loads(items[0].figure_json)
            self.assertEqual(figure["layout"]["meta"]["f1ExplorerKind"], "pairGap")
            self.assertFalse((Path(temporary) / "pair_gap.png").exists())

            make_driver_laps.return_value = self.drivers[:1]
            single = SimpleNamespace(name="Race", laps=_laps([self.rows[0]]),
                                     race_control_messages=None, track_status=None)
            execute(single, MagicMock(), temporary)
            self.assertEqual(len(items), 1)


if __name__ == "__main__":
    unittest.main()
