import json
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas
import pytest
from fastf1.core import Laps
from PIL import Image

from f1_explorer.visualizations import run_volume
from f1_explorer.visualizations.report import SessionReport
from f1_explorer.visualizations.run_volume import (
    _laps_without_pit_laps,
    _make_interactive_laptime_by_lap_number,
    _make_interactive_laptime_by_timing,
    plot_laptime,
    plot_pit_time,
)


def _laps(driver_numbers: list[str], lap_numbers: list[int]) -> Laps:
    count = len(driver_numbers)
    return Laps(pandas.DataFrame({
        "DriverNumber": driver_numbers,
        "LapNumber": lap_numbers,
        "LapTime": pandas.to_timedelta([f"{80 + index}s" for index in range(count)]),
        "Driver": driver_numbers,
        "Compound": ["SOFT"] * count,
        "TyreLife": list(range(1, count + 1)),
        "Stint": [1] * count,
        "PitInTime": pandas.to_timedelta([None] * count),
        "PitOutTime": pandas.to_timedelta([None] * count),
        "LapStartTime": pandas.to_timedelta([f"{index * 90}s" for index in range(count)]),
        "LapStartDate": pandas.to_datetime([f"2026-08-23 13:{index:02d}:00" for index in range(count)]),
    }))


def _pit_figure(laps, drivers=None):
    session = SimpleNamespace(
        laps=laps, drivers=["1"] if drivers is None else drivers,
        get_driver=lambda number: SimpleNamespace(Abbreviation=f"D{number}"),
    )
    with patch("f1_explorer.visualizations.run_volume.save_plotly") as save:
        plot_pit_time(session, MagicMock(), output_dir="test-output")
    return save.call_args.args[0]


def _pit_laps():
    laps = _laps(["1", "1"], [1, 2])
    laps.loc[0, "PitInTime"] = pandas.to_timedelta(85, unit="s")
    laps.loc[1, "PitOutTime"] = pandas.to_timedelta(110, unit="s")
    return laps


@pytest.mark.parametrize("drivers,lap_numbers", [([], []), (["1"], []), (["1"], [1, 2])])
def test_pit_table_with_no_stops_has_missing_statistics(drivers, lap_numbers):
    laps = _laps(["1"] * len(lap_numbers), lap_numbers)
    table = _pit_figure(laps, drivers).data[0]
    assert list(table.header.values) == ["", "avg"]
    assert list(table.cells.values[-1]) == ["0<br>—<br>—<br>—"]


def test_first_recorded_lap_can_be_pit_in_and_input_is_not_modified():
    laps = _pit_laps().iloc[::-1]  # Selection must be sorted by lap number.
    before = laps.copy(deep=True)
    table = _pit_figure(laps, ["16", "1"]).data[0]
    assert list(table.header.values) == ["", "D1", "avg"]
    assert list(table.cells.values[1]) == ["2<br>25.000<br>5.000<br>20.000<br>80.000<br>81.000<br>161.0"]
    assert list(table.cells.values[-1]) == ["1<br>25.000<br>25.000<br>25.000"]
    pandas.testing.assert_frame_equal(laps, before)


@pytest.mark.parametrize("column,index,value", [
    ("PitInTime", 0, pandas.NaT),
    ("LapStartTime", 1, pandas.NaT),
    ("PitOutTime", 1, pandas.NaT),
    ("PitInTime", 0, pandas.to_timedelta(95, unit="s")),
    ("PitOutTime", 1, pandas.to_timedelta(80, unit="s")),
    ("LapNumber", 0, 0),  # A missing intervening lap is not a matching pit-in.
    ("LapNumber", 0, float("nan")),
])
def test_unmatched_or_invalid_pit_timing_is_excluded(column, index, value):
    laps = _pit_laps()
    laps.loc[index, column] = value
    table = _pit_figure(laps).data[0]
    assert list(table.header.values) == ["", "avg"]
    assert list(table.cells.values[-1]) == ["0<br>—<br>—<br>—"]


@pytest.mark.parametrize("missing_index", [0, 1])
def test_missing_laptime_preserves_measured_pit_duration(missing_index):
    laps = _pit_laps()
    laps.loc[missing_index, "LapTime"] = pandas.NaT
    table = _pit_figure(laps).data[0]
    fields = table.cells.values[1][0].split("<br>")
    assert fields[:4] == ["2", "25.000", "5.000", "20.000"]
    assert fields[4 + missing_index] == "—"
    assert fields[-1] == "—"
    assert list(table.cells.values[-1]) == ["1<br>25.000<br>25.000<br>25.000"]


def test_pit_summary_uses_only_matched_measurements_across_drivers():
    laps = pandas.concat([_pit_laps(), _pit_laps(), _pit_laps()], ignore_index=True)
    laps.loc[2:3, "DriverNumber"] = "16"
    laps.loc[3, "PitOutTime"] = pandas.to_timedelta(120, unit="s")
    laps.loc[4:5, "DriverNumber"] = "22"
    laps.loc[4, "PitInTime"] = pandas.NaT
    table = _pit_figure(Laps(laps), ["1", "16", "22"]).data[0]
    assert list(table.header.values) == ["", "D1", "D16", "avg"]
    assert list(table.cells.values[-1]) == ["2<br>30.000<br>25.000<br>35.000"]


def test_initial_pit_out_is_not_a_stop_and_later_stop_is_preserved():
    laps = _laps(["1"] * 3, [1, 2, 3])
    laps.loc[0, "PitOutTime"] = pandas.to_timedelta(5, unit="s")
    laps.loc[1, "PitInTime"] = pandas.to_timedelta(170, unit="s")
    laps.loc[2, "PitOutTime"] = pandas.to_timedelta(195, unit="s")
    table = _pit_figure(laps).data[0]
    assert list(table.cells.values[1]) == ["3<br>25.000<br>10.000<br>15.000<br>81.000<br>82.000<br>163.0"]
    assert list(table.cells.values[-1]) == ["1<br>25.000<br>25.000<br>25.000"]


@pytest.mark.parametrize(("name", "prefix"), [("Qualifying", "Q"), ("Sprint Qualifying", "SQ")])
def test_qualifying_laptime_table_has_one_section_per_qualifying_period(name, prefix):
    q1 = _laps(["1", "16"], [1, 1])
    q2 = _laps(["1", "16"], [2, 2])
    q3 = _laps(["1"], [3])
    abbreviations = {"1": "VER", "16": "LEC"}
    session = SimpleNamespace(
        name=name,
        drivers=["1", "16"],
        laps=q1,
        get_driver=lambda driver: SimpleNamespace(Abbreviation=abbreviations[str(driver)]),
    )

    labels = [f"{prefix}{number}" for number in range(1, 4)]
    with patch("f1_explorer.visualizations.run_volume.save_plotly") as save:
        plot_laptime(session, MagicMock(), periods=list(zip(labels, (q1, q2, q3))),
                     exclude_pit_laps=True, output_dir="test-output")

    figure = save.call_args.args[0]
    assert len(figure.data) == 3
    assert [trace.header.values[0] for trace in figure.data] == [f"{label} Lap" for label in labels]
    assert list(figure.data[2].header.values) == [f"{prefix}3 Lap", "VER"]


def test_qualifying_laptime_table_excludes_pit_laps_and_packs_remaining_laps():
    q1 = _laps(
        ["1"] * 6 + ["16"] * 6,
        [1, 2, 3, 4, 5, 6] * 2,
    )
    q1.loc[q1.index[[0, 4, 6, 10]], "PitOutTime"] = pandas.to_timedelta([10, 20, 30, 40], unit="s")
    q1.loc[q1.index[[3, 9]], "PitInTime"] = pandas.to_timedelta([250, 260], unit="s")
    q1.loc[q1.index[[4, 5, 10, 11]], "Stint"] = 2
    abbreviations = {"1": "VER", "16": "LEC"}
    session = SimpleNamespace(
        name="Qualifying",
        drivers=["1", "16"],
        laps=q1,
        get_driver=lambda driver: SimpleNamespace(Abbreviation=abbreviations[str(driver)]),
    )

    with patch("f1_explorer.visualizations.run_volume.save_plotly") as save:
        plot_laptime(session, MagicMock(), periods=[("Q1", q1)],
                     exclude_pit_laps=True, output_dir="test-output")

    table = save.call_args.args[0].data[0]
    assert list(table.cells.values[0]) == ["1", "2", "3"]
    assert list(table.cells.values[1]) == ["81.0<br>(S1)", "82.0<br>(S1)", "85.0<br>(S2)"]
    assert list(table.cells.values[2]) == ["87.0<br>(S1)", "88.0<br>(S1)", "91.0<br>(S2)"]


def test_qualifying_laptime_by_timing_uses_table_laps_and_breaks_lines_between_stints():
    laps = _laps(["1"] * 6, [1, 2, 3, 4, 5, 6])
    laps.loc[laps.index[[0, 4]], "PitOutTime"] = pandas.to_timedelta([10, 20], unit="s")
    laps.loc[laps.index[3], "PitInTime"] = pandas.to_timedelta(250, unit="s")
    laps.loc[laps.index[[4, 5]], "Stint"] = 2
    session = SimpleNamespace(laps=laps, results=pandas.DataFrame())

    displayed_laps = _laps_without_pit_laps(laps)
    figure = _make_interactive_laptime_by_timing(session, displayed_laps)

    assert list(displayed_laps.LapNumber) == [2, 3, 6]
    assert list(figure.data[0].x) == [
        pandas.Timestamp("2026-08-23 13:01:00"),
        pandas.Timestamp("2026-08-23 13:02:00"),
        None,
        pandas.Timestamp("2026-08-23 13:05:00"),
    ]
    assert list(figure.data[0].y) == [81.0, 82.0, None, 85.0]
    assert [row[0] for row in figure.data[0].customdata] == [2, 3, None, 6]
    assert figure.layout.xaxis.tickformat == "%H:%M"
    assert figure.data[0].line.color == "gray"
    assert figure.data[0].line.dash == "solid"


@pytest.mark.parametrize("name", ["Practice 1", "Race", "Sprint"])
def test_laptime_charts_use_team_color_and_camera_dash(name):
    laps = _laps(["1", "22"], [1, 1])
    laps["Team"] = ["Shared Team", "Shared Team"]
    laps["IsAccurate"] = True
    laps["Deleted"] = False
    laps["TrackStatus"] = "1"
    session = SimpleNamespace(
        name=name, laps=laps, results=pandas.DataFrame(),
        event=SimpleNamespace(year=2025),
    )

    with patch("fastf1.plotting.get_team_color", return_value="#123456"):
        figures = (
            _make_interactive_laptime_by_timing(session),
            _make_interactive_laptime_by_lap_number(session),
        )

    for figure in figures:
        assert [trace.line.color for trace in figure.data] == ["#123456", "#123456"]
        assert [trace.line.dash for trace in figure.data] == ["solid", "dash"]


def _race_session(name: str) -> SimpleNamespace:
    starts = pandas.to_datetime([
        "2026-08-23 13:00:00",
        "2026-08-23 13:02:00",
        "2026-08-23 13:04:00",
        "2026-08-23 13:07:00",
        "2026-08-23 13:09:00",
    ])
    laps = Laps(pandas.DataFrame({
        "DriverNumber": ["1"] * 5,
        "Driver": ["VER"] * 5,
        "LapNumber": [1, 2, 3, 4, 5],
        "LapTime": pandas.to_timedelta([80, 90, 120, 85, 110], unit="s"),
        "Compound": ["MEDIUM"] * 5,
        "TyreLife": [1, 2, 3, 4, 5],
        "Stint": [1] * 5,
        "PitInTime": pandas.to_timedelta([None, None, None, None, 780], unit="s"),
        "PitOutTime": pandas.to_timedelta([None] * 5, unit="s"),
        "TrackStatus": ["1", "1", "2", "1", "1"],
        "IsAccurate": [True] * 5,
        "Deleted": [False] * 5,
        "FastF1Generated": [False] * 5,
        "LapStartDate": starts,
        "LapStartTime": pandas.to_timedelta([0, 120, 240, 420, 540], unit="s"),
    }))
    messages = pandas.DataFrame({
        "Time": pandas.to_datetime(["2026-08-23 13:02:30"]),
        "Flag": ["BLUE"],
        "Scope": ["Driver"],
        "RacingNumber": ["1"],
    })
    return SimpleNamespace(
        name=name,
        laps=laps,
        race_control_messages=messages,
        t0_date=pandas.Timestamp("2026-08-23 13:00:00"),
        results=pandas.DataFrame({"DriverNumber": ["1"], "Position": [1]}),
    )


@pytest.mark.parametrize("gap_ns,own_crossing,close,ahead", [
    (1_999_999_999, False, True, "16"),
    (2_000_000_000, False, True, "16"),
    (2_000_000_001, False, False, "16"),
    (2_000_000_000, True, False, "unknown"),
    (None, False, False, "unknown"),
])
def test_lap_start_proximity_marker(gap_ns, own_crossing, close, ahead):
    laps = _laps(["16", "1", "1"], [1, 1, 2])
    laps["IsAccurate"] = True
    laps["Deleted"] = False
    laps["TrackStatus"] = "1"
    crossing = pandas.to_timedelta(80, unit="s")
    laps["Time"] = pandas.to_timedelta([80, 81 if own_crossing else None, 164], unit="s")
    start = crossing + pandas.to_timedelta(gap_ns, unit="ns") if gap_ns is not None else pandas.NaT
    zero = pandas.to_timedelta(0, unit="s")
    laps["LapStartTime"] = [zero, zero, start]
    session = _race_session("Race")
    session.laps = laps

    figure = _make_interactive_laptime_by_lap_number(session)
    driver = next(trace for trace in figure.data if trace.name == "1")
    assert driver.marker.color[1] == ("white" if close else driver.line.color)
    assert list(driver.customdata[1][3:5]) == [ahead, "unknown" if ahead == "unknown" else "2.000s"]


def test_race_and_sprint_interactive_laptime_range_uses_narrower_window():
    for name in ("Race", "Sprint"):
        figure = _make_interactive_laptime_by_lap_number(_race_session(name))

        assert list(figure.layout.yaxis.range) == [94.5, 79.5]
        assert figure.layout.yaxis.autorange is False
        assert list(figure.data[0].y) == [80.0, 90.0, 120.0, 85.0, 110.0]


def test_race_interactive_laptime_range_can_use_laptime_graph_window():
    session = _race_session("Race")
    session.laps.loc[session.laps.index[4], "IsAccurate"] = False

    figure = _make_interactive_laptime_by_lap_number(session)

    assert list(figure.layout.yaxis.range) == [90.1, 79.9]


@pytest.mark.parametrize("name", ["Race", "Sprint"])
def test_interactive_range_without_clean_or_timed_laps(name):
    session = _race_session(name)
    session.laps["IsAccurate"] = False
    session.laps["LapTime"] = pandas.to_timedelta([80.75, 83, 91.25, 85, 87], unit="s")
    figure = _make_interactive_laptime_by_lap_number(session)
    assert list(figure.layout.yaxis.range) == [91.35, 80.65]
    assert list(figure.data[0].y) == [80.75, 83, 91.25, 85, 87]

    session.laps.loc[:, "LapTime"] = pandas.NaT
    with patch("f1_explorer.visualizations.run_volume.current_report") as report:
        run_volume.plot_laptime_by_lap_number(session, MagicMock())
    report.return_value.register_plotly.assert_not_called()


def test_non_race_interactive_laptime_range_keeps_full_autorange():
    figure = _make_interactive_laptime_by_lap_number(_race_session("Qualifying"))

    assert "driverNumbers" not in figure.layout.meta
    assert figure.layout.yaxis.range is None
    assert figure.layout.yaxis.autorange == "reversed"
    assert figure.data[0].line.color == "gray"
    assert figure.data[0].line.dash == "solid"


@pytest.mark.parametrize("session_start", [None, pandas.NaT])
def test_missing_session_start_keeps_missing_lap_start(session_start):
    from f1_explorer.visualizations.run_volume import _lap_start_dates
    from types import SimpleNamespace

    laps = pandas.DataFrame({"LapStartDate": [pandas.Timestamp("2026-10-01"), pandas.NaT],
                             "LapStartTime": pandas.to_timedelta([0, 10], unit="s")})
    starts = _lap_start_dates(SimpleNamespace(t0_date=session_start), laps)
    assert starts.iloc[0] == pandas.Timestamp("2026-10-01")
    assert pandas.isna(starts.iloc[1])


@pytest.mark.parametrize(
    "plot_function",
    [run_volume.plot_laptime_by_lap_number, run_volume.plot_laptime_by_timing],
    ids=["lap_number", "timing"],
)
@pytest.mark.parametrize("seconds", [[], [None, None], [81.5, None, 80.75]])
def test_static_laptime_minimum_is_finite_and_preserves_fraction(plot_function, seconds):
    laps = _laps(["1"] * len(seconds), list(range(1, len(seconds) + 1)))
    laps["LapTime"] = pandas.to_timedelta(seconds, unit="s")
    laps["Team"] = ""
    session = SimpleNamespace(laps=laps, event=SimpleNamespace(year=2026))
    fig, ax, log = MagicMock(), MagicMock(), MagicMock()
    with (
        patch.object(run_volume.plt, "subplots", return_value=(fig, ax)) as create,
        patch.object(run_volume.plt, "close") as close,
        patch.object(run_volume, "save_matplotlib") as save,
        patch.object(run_volume, "current_report", return_value=None),
    ):
        plot_function(session, log, output_dir="test-output")
    if not seconds or all(value is None for value in seconds):
        create.assert_not_called()
        save.assert_not_called()
        log.info.assert_called_once()
    else:
        ax.set_ylim.assert_called_once_with(top=80.75, bottom=80.75 * 1.25)
        save.assert_called_once()
        close.assert_called_once_with(fig)


_LAPTIME_PLOTS = [
    (run_volume.plot_laptime_by_lap_number, "laptime_by_lap_number.png"),
    (run_volume.plot_laptime_by_timing, "laptime_by_timing.png"),
]
_LAPTIME_TITLES = {
    "laptime_by_lap_number.png": "Lap Time by Lap Number",
    "laptime_by_timing.png": "Lap Time by Session Time",
}


def _laptime_session():
    session = _race_session("Practice 1")
    session.laps["Team"] = ""
    session.event = SimpleNamespace(year=2026)
    return session


@pytest.mark.parametrize("plot_function,filename", _LAPTIME_PLOTS, ids=["lap_number", "timing"])
@pytest.mark.parametrize("has_times", [True, False], ids=["timed", "missing"])
def test_report_builds_only_interactive_laptime_with_valid_times(plot_function, filename, has_times, tmp_path):
    session = _laptime_session()
    if not has_times:
        session.laps.loc[:, "LapTime"] = pandas.NaT
    output_dir = tmp_path / "Practice 1"
    report = SessionReport(session, output_dir)
    with (
        report,
        patch.object(run_volume.plt, "subplots", side_effect=AssertionError("static figure built")),
    ):
        plot_function(session, MagicMock(), output_dir=output_dir)

    with patch("f1_explorer.visualizations.report._plotly_js", return_value=""):
        html = report.write().read_text(encoding="utf-8")
    assert (f'<p class="source">{filename}</p>' in html) is has_times
    payloads = re.findall(r'<script type="application/json" id="figure-data-[^"]+">(.*?)</script>', html, re.S)
    assert len(payloads) == int(has_times)
    assert not (output_dir / filename).exists()
    if has_times:
        figure = json.loads(payloads[0])
        assert figure["layout"]["title"]["text"] == f"{_LAPTIME_TITLES[filename]} (interactive)"
        trace, = figure["data"]
        assert len(trace["x"]) == 5
        assert list(trace["y"]) == [80, 90, 120, 85, 110]
        if filename == "laptime_by_lap_number.png":
            assert list(trace["x"]) == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("plot_function,filename", _LAPTIME_PLOTS, ids=["lap_number", "timing"])
def test_standalone_laptime_saves_png(plot_function, filename, tmp_path):
    session = _laptime_session()
    output_dir = tmp_path / "Practice 1"

    plot_function(session, MagicMock(), output_dir=output_dir)

    with Image.open(output_dir / filename) as image:
        assert image.format == "PNG"
        image.verify()


def test_timing_minimum_ignores_pit_lap_when_excluded():
    laps = _laps(["1"] * 3, [1, 2, 3])
    laps["LapTime"] = pandas.to_timedelta([78.5, 80.75, 81.5], unit="s")
    laps["Team"] = ""
    laps.loc[laps.index[0], "PitOutTime"] = pandas.to_timedelta(10, unit="s")
    session = SimpleNamespace(laps=laps, event=SimpleNamespace(year=2026))
    fig, ax, log = MagicMock(), MagicMock(), MagicMock()
    with (
        patch.object(run_volume.plt, "subplots", return_value=(fig, ax)) as create,
        patch.object(run_volume, "save_matplotlib") as save,
        patch.object(run_volume, "current_report", return_value=None),
    ):
        run_volume.plot_laptime_by_timing(session, log, output_dir="test-output", exclude_pit_laps=True)
    create.assert_called_once()
    ax.set_ylim.assert_called_once_with(top=80.75, bottom=80.75 * 1.25)
    save.assert_called_once()


@pytest.mark.parametrize("name,prefix", [("Qualifying", "Q"), ("Sprint Qualifying", "SQ")])
@pytest.mark.parametrize("periods_available", [True, False])
def test_qualifying_table_and_timing_share_period_laps(name, prefix, periods_available, tmp_path):
    laps = _laps(["1"] * 5, [1, 2, 3, 4, 5])
    laps["Team"] = ""
    laps.loc[3, "PitInTime"] = pandas.to_timedelta(18, unit="s")
    laps.loc[4, "Stint"] = 2
    session = SimpleNamespace(
        name=name, laps=laps, drivers=["1"], event=SimpleNamespace(year=2026),
        get_driver=lambda _: SimpleNamespace(Abbreviation="VER"),
    )
    periods = (
        [(f"{prefix}1", laps.iloc[[2, 3]]), (f"{prefix}2", None), (f"{prefix}3", laps.iloc[[4]])]
        if periods_available else
        [(f"{prefix}1", None), (f"{prefix}2", None), (f"{prefix}3", None)]
    )
    with (
        patch.object(run_volume, "save_plotly") as table,
        patch.object(run_volume, "save_matplotlib") as static,
        patch.object(run_volume, "current_report") as report,
    ):
        plot_laptime(session, MagicMock(), periods=periods, exclude_pit_laps=True, output_dir=tmp_path)
        run_volume.plot_laptime_by_timing(session, MagicMock(), periods=periods, exclude_pit_laps=True,
                                          output_dir=tmp_path)

    tables = table.call_args.args[0].data
    expected = [82, 84] if periods_available else [80, 81, 82, 84]
    assert [t.header.values[0] for t in tables] == (
        [f"{prefix}1 Lap", f"{prefix}3 Lap"] if periods_available else ["Qualifying Lap"]
    )
    assert [float(cell.split("<")[0]) for t in tables for cell in t.cells.values[1]] == expected
    static.assert_not_called()
    chart = report.return_value.register_plotly.call_args.args[0]
    assert list(chart.data[0].y) == [*expected[:-1], None, expected[-1]]


def _race_lap_cells(laps, name):
    session = SimpleNamespace(
        name=name, laps=laps, drivers=["1"],
        get_driver=lambda _: SimpleNamespace(Abbreviation="D1"),
    )
    with patch.object(run_volume, "save_plotly") as save:
        plot_laptime(session, MagicMock(), output_dir="test-output")
    return list(save.call_args.args[0].data[0].cells.values[1])


@pytest.mark.parametrize("name", ["Race", "Sprint"])
def test_race_lap_cells_match_stop_observations(name):
    laps = _pit_laps()
    laps["Time"] = pandas.to_timedelta([88, 180], unit="s")
    laps.loc[1, "LapTime"] = pandas.NaT
    assert _race_lap_cells(laps, name) == [
        "80.0<br>(5.000<br>85.000)", "—<br>(20.000<br>70.000)",
    ]
    assert _pit_figure(laps).data[0].cells.values[1][0].split("<br>")[1:4] == [
        "25.000", "5.000", "20.000",
    ]


def test_race_lap_cells_preserve_partial_and_unmatched_pit_laps():
    laps = _pit_laps()
    laps.loc[1, "LapNumber"] = 3
    laps["Time"] = pandas.to_timedelta([89, None], unit="s")
    laps.loc[0, "LapStartTime"] = pandas.NaT
    laps.loc[1, "PitInTime"] = pandas.to_timedelta(175, unit="s")
    assert _race_lap_cells(laps, "Race") == [
        "80.0<br>(4.000<br>—)", "81.0<br>(—<br>/20.000)",
    ]
    assert _pit_figure(laps).data[0].cells.values[-1][0] == "0<br>—<br>—<br>—"


def test_race_lap_cells_mark_inverted_intervals_as_missing():
    laps = _pit_laps()
    laps["Time"] = pandas.to_timedelta([88, 88], unit="s")
    laps.loc[0, "PitInTime"] = pandas.to_timedelta(95, unit="s")
    assert _race_lap_cells(laps, "Race") == [
        "80.0<br>(—<br>95.000)", "81.0<br>(20.000<br>—)",
    ]


def test_race_lap_cell_falls_back_to_time_when_next_start_is_missing():
    laps = _pit_laps()
    laps["Time"] = pandas.to_timedelta([88, 180], unit="s")
    laps.loc[1, "LapStartTime"] = pandas.NaT
    assert _race_lap_cells(laps, "Race") == [
        "80.0<br>(3.000<br>85.000)", "81.0<br>(—<br>70.000)",
    ]


def test_race_lap_cell_with_next_lap_number_missing_uses_lap_time():
    laps = _pit_laps()
    laps["Time"] = pandas.to_timedelta([88, 180], unit="s")
    laps.loc[1, "LapNumber"] = float("nan")
    assert _race_lap_cells(laps, "Race") == [
        "80.0<br>(3.000<br>85.000)", "81.0<br>(20.000<br>70.000)",
    ]


def test_race_lap_cell_with_both_stops_uses_observed_lap_end():
    laps = _pit_laps()
    laps["Time"] = pandas.to_timedelta([88, 180], unit="s")
    laps.loc[1, "PitInTime"] = pandas.to_timedelta(175, unit="s")
    assert _race_lap_cells(laps, "Race") == [
        "80.0<br>(5.000<br>85.000)", "81.0<br>(5.000<br>/20.000)",
    ]


def test_qualifying_lap_cells_keep_derived_pit_intervals():
    laps = _laps(["1", "1"], [1, 2])
    laps.loc[0, "PitInTime"] = pandas.to_timedelta(75, unit="s")
    laps.loc[1, "PitOutTime"] = pandas.to_timedelta(110, unit="s")
    assert _race_lap_cells(laps, "Qualifying") == [
        "80.0<br>(5.000<br>75.000)", "81.0<br>(20.000<br>61.000)",
    ]


@pytest.mark.parametrize("name", ["Race", "Sprint", "Practice 1", "Qualifying"])
def test_laptime_table_driver_selection_preserves_exported_columns(name, tmp_path):
    laps = _laps(["1", "44", "7"], [1, 1, 1])
    laps["Compound"] = ["SOFT", "HARD", "MEDIUM"]
    session = SimpleNamespace(
        name=name, laps=laps, drivers=[44, 99, 7, 1],
        get_driver=lambda n: SimpleNamespace(Abbreviation="ALT" if n == 7 else "DUP", TeamName=f"Team {n}"),
    )
    with patch.object(run_volume.go.Figure, "write_image", autospec=True) as export:
        plot_laptime(session, MagicMock(), output_dir=tmp_path)
    figure, path = export.call_args.args
    assert path == tmp_path / "laptime_table.png"
    if name in ("Race", "Sprint"):
        assert figure.layout.meta == {
            "f1ExplorerKind": "raceLapTimeTable", "driverNumbers": ["44", "7", "1"],
            "driverNames": ["DUP", "ALT", "DUP"], "driverTeams": ["Team 44", "Team 7", "Team 1"],
        }
    else:
        assert figure.layout.meta is None
    table = figure.data[0]
    assert list(table.header.values[1:]) == ["DUP", "ALT", "DUP"]
    if name in ("Race", "Sprint"):
        assert table.header.values[0] == "Lap"
    assert [column[0] for column in table.cells.values] == ["1", "81.0", "82.0", "80.0"]
    assert [column[0] for column in table.cells.fill.color[1:]] == [
        run_volume.constants.compound_color[compound] for compound in ("HARD", "MEDIUM", "SOFT")
    ]


@pytest.mark.parametrize("abbreviation", [pandas.NA, float("nan"), "  "])
def test_race_laptime_table_uses_number_for_missing_abbreviation(abbreviation):
    session = SimpleNamespace(
        name="Race", laps=_laps(["7"], [1]), drivers=["7"],
        get_driver=lambda _: SimpleNamespace(Abbreviation=abbreviation),
    )
    with patch.object(run_volume, "save_plotly") as save:
        plot_laptime(session, MagicMock(), output_dir="test-output")
    assert list(save.call_args.args[0].data[0].header.values) == ["Lap", "#7"]
    assert save.call_args.args[0].layout.meta["driverNames"] == ["#7"]


@pytest.mark.parametrize("name", ["Race", "Sprint"])
def test_laptime_chart_selection_follows_timed_traces_in_classification_order(name):
    session = _race_session(name)
    session.laps = _laps(["1", "7", "44"], [1, 1, 1])
    session.laps["Driver"] = ["DUP", "ALT", "DUP"]
    session.laps["Team"] = ["Red", "Blue", "Blue"]
    session.laps["IsAccurate"] = True
    session.laps["Deleted"] = False
    session.laps["TrackStatus"] = "1"
    session.laps.loc[1, "LapTime"] = pandas.NaT
    session.results = pandas.DataFrame({"DriverNumber": ["44", "7", "1"], "Position": [1, 2, 3]})
    figure = _make_interactive_laptime_by_lap_number(session)
    assert figure.layout.meta == {
        "f1ExplorerKind": "raceLapTime", "f1ExplorerDisplayRules": True,
        "driverNumbers": ["44", "1"], "driverNames": ["DUP", "DUP"], "driverTeams": ["Blue", "Red"],
    }
    assert [list(trace.y) for trace in figure.data] == [[82.0], [80.0]]


@pytest.mark.parametrize("name", ["Race", "Sprint"])
def test_race_team_selection_uses_first_known_team_even_on_untimed_laps(name):
    session = _race_session(name)
    session.drivers = ["1"]
    session.get_driver = lambda number: SimpleNamespace(Abbreviation="VER", TeamName=pandas.NA)
    session.laps["Team"] = [pandas.NA, " ", " Red ", None, None]
    session.laps.loc[2, "LapTime"] = pandas.NaT

    chart = _make_interactive_laptime_by_lap_number(session)
    with patch.object(run_volume, "save_plotly") as save:
        plot_laptime(session, MagicMock(), output_dir="test-output")
    table = save.call_args.args[0]
    assert chart.layout.meta["driverTeams"] == table.layout.meta["driverTeams"] == ["Red"]
    assert chart.layout.showlegend is True
