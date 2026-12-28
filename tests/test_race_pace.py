"""Tests for race-pace comparison calculations and its report card."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from collections import defaultdict

import pandas as pd
import plotly.graph_objects as go

from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.domain.lap import Lap
from f1_explorer.visualizations.domain.tyre import Tyre
from f1_explorer.visualizations.race_metrics import GapObservation, gap_observations_all
from f1_explorer.visualizations.race_pace import (
    TRAFFIC_GAP_SECONDS,
    AlignmentWindow,
    VARIANTS,
    build_pace_figure,
    classify_lap,
    classify_laps,
    compute_pace_analysis,
    execute,
    reference_from_order,
    traffic_flags,
)
from f1_explorer.visualizations.race_pace_report import pace_details


_DEFAULT_TYRE_LIFE = object()


def _row(
    number: int,
    lap: int | float,
    seconds: float | None,
    *,
    name: str | None = None,
    stint: int | float = 1,
    compound: str | None = "SOFT",
    tyre_life: float | None | object = _DEFAULT_TYRE_LIFE,
    position: int | None = None,
    at: float | None = None,
    pit_in: bool = False,
    pit_out: bool = False,
    deleted: bool = False,
    accurate: bool = True,
    track_status: str = "1",
) -> dict:
    life = lap if tyre_life is _DEFAULT_TYRE_LIFE else tyre_life
    return {
        "DriverNumber": str(number),
        "Driver": name if name is not None else f"D{number}",
        "Team": "Team",
        "LapNumber": lap,
        "LapTime": None if seconds is None else pd.Timedelta(seconds=seconds),
        "Stint": stint,
        "Compound": compound,
        "TyreLife": life,
        "Position": position,
        "Time": None if at is None else pd.Timedelta(seconds=at),
        "PitInTime": pd.Timedelta(seconds=at if at is not None else 1) if pit_in else pd.NaT,
        "PitOutTime": pd.Timedelta(seconds=at if at is not None else 1) if pit_out else pd.NaT,
        "Deleted": deleted,
        "DeletedReason": "",
        "IsAccurate": accurate,
        "TrackStatus": track_status,
    }


def _laps(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _driver_laps(rows: list[dict]) -> list[DriverLaps]:
    drivers: dict[int, Driver] = {}
    laps: dict[int, dict[int, Lap]] = defaultdict(dict)
    for row in rows:
        number = int(row["DriverNumber"])
        drivers.setdefault(number, Driver(number, row["Driver"], row["Team"]))
        laps[number][int(row["LapNumber"])] = Lap(
            None if row["LapTime"] is None or pd.isna(row["LapTime"])
            else row["LapTime"].total_seconds(),
            None if row["Time"] is None or pd.isna(row["Time"]) else row["Time"],
            row["Position"],
            is_pit_out_lap=not pd.isna(row["PitOutTime"]),
            tyre=Tyre(row["Compound"] or "UNKNOWN", True),
        )
    return [DriverLaps(drivers[number], laps[number]) for number in laps]


def _gaps(rows: list[dict]) -> dict[int, list[GapObservation]]:
    return gap_observations_all(_driver_laps(rows), ahead=True)


def _driver_laps_from_frame(frame: pd.DataFrame) -> list[DriverLaps]:
    return _driver_laps(frame.to_dict("records"))


class RacePaceClassificationTest(unittest.TestCase):
    def test_base_exclusion_reasons_are_recorded_per_lap(self):
        cases = [
            ({**_row(1, 1, 90.0), "LapTime": pd.NaT}, ("missing", "start")),
            (_row(1, 1, 90.0), ("start",)),
            (_row(1, 5, 90.0, pit_in=True), ("pit",)),
            (_row(1, 5, 90.0, pit_out=True), ("pit",)),
            (_row(1, 5, 90.0, deleted=True), ("deleted",)),
            (_row(1, 5, 90.0, accurate=False), ("inaccurate",)),
            (_row(1, 5, 90.0, track_status="2"), ("yellow_flag",)),
            (_row(1, 5, 90.0, track_status="12"), ("yellow_flag",)),
            (_row(1, 5, 90.0, track_status="3"), ("red_flag",)),
            (_row(1, 5, 90.0, track_status="5"), ("red_flag",)),
            (_row(1, 5, 90.0, track_status="4"), ("safety_car",)),
            (_row(1, 5, 90.0, track_status="124"), ("safety_car", "yellow_flag")),
            (_row(1, 5, 90.0, track_status="6"), ("virtual_safety_car",)),
            (_row(1, 5, 90.0, track_status="671"), ("virtual_safety_car",)),
            (_row(1, 5, 90.0, track_status="9"), ("track_status",)),
            (_row(1, 5, 90.0, compound=None, tyre_life=None), ()),
        ]
        for row, expected in cases:
            with self.subTest(expected=expected, track_status=row["TrackStatus"]):
                record = classify_lap(pd.Series(row))
                self.assertIsNotNone(record)
                self.assertEqual(record.reasons, expected)
        self.assertEqual(classify_laps(_laps([{"LapNumber": 1.0}])), ())

    def test_missing_tyre_life_and_compound_are_not_treated_as_zero(self):
        record = classify_lap(pd.Series(_row(1, 4, 90.0, compound=None, tyre_life=None)))
        assert record is not None
        self.assertIsNone(record.tyre_life)
        self.assertEqual(record.compound, "不明")
        self.assertEqual(record.reasons, ())


class TrafficEstimateTest(unittest.TestCase):
    def test_traffic_flags_use_same_lap_gap_and_skip_unclean_laps(self):
        rows = [
            _row(1, 2, 90.0, at=180.0, position=1),
            _row(2, 2, 90.5, at=180.4, position=2),   # 0.4 s -> flagged
            _row(3, 2, 91.0, at=181.5, position=3),   # 1.1 s -> clean
            _row(4, 2, 92.0, at=182.0, position=4, deleted=True),
        ]
        records = classify_laps(_laps(rows))
        flags = traffic_flags(records, _gaps(rows))
        self.assertEqual(flags, {2: {2: 0.4}})

    def test_traffic_threshold_is_exclusive(self):
        rows = [
            _row(1, 2, 90.0, at=180.0, position=1),
            _row(2, 2, 90.0, at=180.0 + TRAFFIC_GAP_SECONDS, position=2),
        ]
        self.assertEqual(traffic_flags(classify_laps(_laps(rows)), _gaps(rows)), {})


class PaceAnalysisTest(unittest.TestCase):
    def test_alignment_narrows_lap_range_and_tyre_life_per_compound(self):
        rows = []
        # Ref car 1: laps 2..5, tyre life 1..4
        for lap in range(2, 6):
            rows.append(_row(1, lap, 90.0, name="VER", at=lap * 90,
                             position=1, compound="SOFT", tyre_life=lap - 1))
        # Car 2: laps 3..6, tyre life 3..6
        for lap in range(3, 7):
            rows.append(_row(2, lap, 91.0, name="NOR", at=lap * 90 + 0.5,
                             position=2, compound="SOFT", tyre_life=lap))
        gaps = _gaps(rows)
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), gaps, {"1": 1, "2": 2})

        by_key = {v.key: v for v in VARIANTS}
        raw = next(table for table in analysis.tables if table.variant.key == by_key["raw-no-traffic"].key)
        lap_only = next(table for table in analysis.tables if table.variant.key == by_key["aligned-lap-no-traffic"].key)
        both = next(table for table in analysis.tables if table.variant.key == by_key["aligned-both-no-traffic"].key)
        both_traffic = next(table for table in analysis.tables if table.variant.key == by_key["aligned-both-traffic"].key)

        raw_groups = {group.driver_number: group for group in raw.groups}
        self.assertEqual(raw_groups[1].adopted_laps, (2, 3, 4, 5))
        self.assertEqual(raw_groups[2].adopted_laps, (3, 4, 5, 6))
        self.assertEqual(raw_groups[2].median, 91.0)
        self.assertEqual(raw_groups[2].delta, 1.0)

        # Common lap range is 3..5; common tyre life is 3..4.
        self.assertEqual(both.windows, (("SOFT", AlignmentWindow((3, 5), (3.0, 4.0))),))
        lap_only_groups = {group.driver_number: group for group in lap_only.groups}
        self.assertEqual(lap_only_groups[1].adopted_laps, (3, 4, 5))
        self.assertEqual(lap_only_groups[2].adopted_laps, (3, 4, 5))
        both_groups = {group.driver_number: group for group in both.groups}
        self.assertEqual(both_groups[1].adopted_laps, (4, 5))
        self.assertEqual(both_groups[2].adopted_laps, (3, 4))
        self.assertEqual(both_groups[1].delta, 0.0)
        self.assertEqual(both_groups[2].delta, 1.0)
        # Traffic exclusion leaves car 2 with one lap: no shared lap window,
        # and its short remaining stint does not define the tyre-life range.
        self.assertEqual(both_traffic.windows, (("SOFT", AlignmentWindow(None, (1.0, 4.0))),))

    def test_median_best_iqr_and_missing_values(self):
        rows = [
            _row(1, 2, 90.0, name="VER", at=180.0, position=1, compound="SOFT"),
            _row(1, 3, 92.0, name="VER", at=272.0, position=1, compound="SOFT"),
            _row(2, 2, 95.0, name="NOR", at=190.0, position=2, compound="HARD"),
            _row(3, 2, 93.0, name="LEC", at=185.0, position=3, compound="SOFT"),
            _row(4, 2, 94.0, name="PIA", at=188.0, position=4, compound="MEDIUM"),
        ]
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), _gaps(rows), {"1": 1, "2": 2, "3": 3, "4": 4})
        raw = analysis.tables[-2]  # raw-no-traffic
        groups = {(group.driver_number, group.compound): group for group in raw.groups}

        # Car 1 on SOFT: [90, 92] -> median 91, best 90, IQR 1.0.
        self.assertEqual(groups[(1, "SOFT")].median, 91.0)
        self.assertEqual(groups[(1, "SOFT")].best, 90.0)
        self.assertEqual(groups[(1, "SOFT")].iqr, 1.0)
        self.assertEqual(groups[(3, "SOFT")].delta, 2.0)
        # No other car has HARD; reference has no HARD laps -> delta is None.
        self.assertIsNone(groups[(2, "HARD")].delta)
        self.assertIsNone(groups[(2, "HARD")].iqr)
        self.assertEqual([group.driver_number for group in raw.groups], [1, 2, 3, 4])

    def test_empty_aligned_window_marks_groups_without_adopted_laps(self):
        rows = [
            _row(1, 2, 90.0, name="VER", at=180.0, position=1, compound="SOFT", tyre_life=1),
            _row(1, 3, 90.0, name="VER", at=270.0, position=1, compound="SOFT", tyre_life=2),
            _row(2, 5, 91.0, name="NOR", at=455.0, position=2, compound="SOFT", tyre_life=10),
            _row(2, 6, 91.0, name="NOR", at=546.0, position=2, compound="SOFT", tyre_life=11),
        ]
        gaps = _gaps(rows)
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), gaps, {"1": 1, "2": 2})
        both = analysis.tables[0]
        self.assertEqual(both.windows, (("SOFT", AlignmentWindow(None, None)),))
        self.assertTrue(all(group.adopted_laps == () for group in both.groups))
        raw = analysis.tables[-2]
        self.assertEqual(len(raw.groups[0].adopted_laps), 2)

    def test_traffic_toggle_changes_only_traffic_variants(self):
        rows = [
            _row(1, 2, 90.0, name="VER", at=180.0, position=1),
            _row(2, 2, 91.0, name="NOR", at=180.3, position=2),
            _row(2, 3, 91.0, name="NOR", at=271.3, position=2),
            _row(1, 3, 90.0, name="VER", at=270.0, position=1),
        ]
        gaps = _gaps(rows)
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), gaps, {"1": 1, "2": 2})
        self.assertEqual(analysis.traffic, {2: {2: 0.3}})
        raw = analysis.tables[-2]
        raw_traffic = analysis.tables[-1]
        self.assertEqual(raw.groups[1].adopted_laps, (2, 3))
        self.assertEqual(raw_traffic.groups[1].adopted_laps, (3,))
        self.assertEqual(raw.groups[1].median, 91.0)
        self.assertEqual(raw_traffic.groups[1].median, 91.0)

    def test_early_retirement_does_not_collapse_the_common_lap_range(self):
        rows = []
        for lap in range(2, 11):
            rows.append(_row(1, lap, 90.0, name="VER", at=lap * 90, position=1))
            rows.append(_row(2, lap, 91.0, name="NOR", at=lap * 90 + 2, position=2))
        # Retired on lap 3: less than half of the race distance.
        rows.append(_row(3, 2, 92.0, name="LEC", at=182.0, position=3, tyre_life=None))
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), _gaps(rows), {"1": 1, "2": 2, "3": 3})
        lap_only = analysis.tables[2]  # aligned-lap-no-traffic
        self.assertEqual(lap_only.windows[0][1].lap_range, (2, 10))
        groups = {group.driver_number: group for group in lap_only.groups}
        self.assertEqual(groups[1].adopted_laps, tuple(range(2, 11)))
        self.assertEqual(groups[3].adopted_laps, (2,))

    def test_reference_median_pools_all_adopted_laps_on_the_same_compound(self):
        rows = [
            _row(1, 2, 90.0, name="VER", stint=1, at=200.0, position=1),
            _row(1, 3, 90.0, name="VER", stint=1, at=300.0, position=1),
            _row(1, 6, 100.0, name="VER", stint=3, at=600.0, position=1),
            _row(1, 7, 100.0, name="VER", stint=3, at=700.0, position=1),
        ]
        for lap in range(2, 8):
            rows.append(_row(2, lap, 95.0, name="NOR", stint=1, at=lap * 100 + 5, position=2))
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), _gaps(rows), {"1": 1, "2": 2})
        raw = analysis.tables[-2]
        groups = {(group.driver_number, group.stint): group for group in raw.groups}
        # Reference median over [90, 90, 100, 100] is 95.0, not the last stint's 100.0.
        self.assertEqual(groups[(1, 1)].delta, -5.0)
        self.assertEqual(groups[(2, 1)].delta, 0.0)

    def test_missing_stint_is_grouped_as_unknown(self):
        rows = [_row(1, 2, 90.0, name="VER", stint=None, compound=None, at=200.0, position=1)]
        figure = build_pace_figure(compute_pace_analysis(classify_laps(_laps(rows)), _gaps(rows), {"1": 1}))
        columns = [list(column) for column in figure.data[0].cells.values]
        self.assertEqual(columns[1], ["不明"])
        self.assertEqual(columns[2], ["不明"])

    def test_custom_traffic_threshold_is_recorded_in_evidence(self):
        rows = [
            _row(1, 2, 90.0, name="VER", at=180.0, position=1),
            _row(2, 2, 91.0, name="NOR", at=180.4, position=2),
        ]
        analysis = compute_pace_analysis(
            classify_laps(_laps(rows)), _gaps(rows), {"1": 1, "2": 2}, traffic_threshold=0.25)
        self.assertEqual(analysis.traffic, {})
        evidence = build_pace_figure(analysis).layout.meta["racePace"]
        self.assertEqual(evidence["traffic_threshold"], 0.25)
        self.assertIn("0.250秒", pace_details({"racePace": evidence}))

    def test_reference_from_order(self):
        self.assertEqual(reference_from_order({"1": 1, "44": 2}), (1, None))
        self.assertEqual(reference_from_order({}), (None, None))


class PaceFigureTest(unittest.TestCase):
    def test_figure_contains_six_variants_and_escaped_evidence(self):
        rows = [
            _row(1, 1, 100.0, name="VER", at=100.0, position=1),
            _row(1, 2, 90.0, name="VER", at=190.0, position=1),
            _row(2, 1, 101.0, name="<script>", at=101.0, position=2, deleted=True),
            _row(2, 2, 91.0, name="<script>", at=190.5, position=2),
        ]
        gaps = _gaps(rows)
        analysis = compute_pace_analysis(classify_laps(_laps(rows)), gaps, {"1": 1, "2": 2})
        figure = build_pace_figure(analysis)
        self.assertEqual(len(figure.data), 1)
        self.assertEqual(figure.data[0].type, "table")
        menu = figure.layout.updatemenus[0]
        self.assertEqual(len(menu.buttons), 6)
        self.assertEqual(menu.active, 0)
        self.assertEqual(menu.buttons[0]["label"], VARIANTS[0].label)
        self.assertEqual([list(column) for column in figure.data[0].cells.values],
                         menu.buttons[0]["args"][0]["cells.values"][0])
        self.assertNotEqual(figure.data[0].cells.values, menu.buttons[-1]["args"][0]["cells.values"][0])
        meta = figure.layout.meta
        self.assertEqual(meta["f1ExplorerKind"], "racePace")
        self.assertEqual(meta["racePace"]["reference"], {"number": 1, "name": "VER"})
        self.assertEqual(meta["racePace"]["traffic_threshold"], 1.0)
        self.assertTrue(any(item["reasons"] == ["start"] for item in meta["racePace"]["exclusions"]))
        self.assertTrue(any("traffic" in item["reasons"] for item in meta["racePace"]["exclusions"]))
        details = pace_details(meta)
        self.assertIn("<details", details)
        self.assertIn("&lt;script&gt;", details)
        self.assertNotIn("<script>", details)

    @patch("f1_explorer.visualizations.race_pace.make_driver_laps_set")
    def test_execute_registers_interactive_card_and_skips_empty_laps(self, make_driver_laps):
        session = SimpleNamespace(
            name="Race",
            event=SimpleNamespace(year=2026, RoundNumber=1, Location="GP"),
            laps=_laps([
                _row(1, 1, 100.0, name="VER", at=100.0, position=1),
                _row(1, 2, 90.0, name="VER", at=190.0, position=1),
                _row(2, 2, 91.0, name="NOR", at=190.3, position=2),
            ]),
            results=pd.DataFrame({"DriverNumber": ["1", "2"], "Position": [1, 2]}),
        )
        from f1_explorer.visualizations.report import SessionReport

        make_driver_laps.side_effect = _driver_laps_from_frame
        with TemporaryDirectory() as temporary:
            with SessionReport(session, temporary) as report:
                execute(session, MagicMock(), temporary)
                items = list(report._items.values())
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].spec_key, "race pace")
            self.assertIsNotNone(items[0].figure_json)
            figure = json.loads(items[0].figure_json)
            self.assertEqual(figure["layout"]["meta"]["f1ExplorerKind"], "racePace")
            self.assertFalse((Path(temporary) / "race_pace.png").exists())

            empty_session = SimpleNamespace(name="Race", laps=_laps([_row(1, 1, None)]))
            execute(empty_session, MagicMock(), temporary)
            self.assertEqual(len(items), 1)
