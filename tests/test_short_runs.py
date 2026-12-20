"""Tests for short-run track visualizations."""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import pandas as pd
import numpy as np
import pytest

from f1_explorer.separator_estimator import SeparatorBoundary
from f1_explorer.visualizations.segment_analysis import (
    CORNER_SPEED_COLORS,
    _corner_segment_colors,
    _corner_speed_color,
    _sector_boundary_distances,
    _structured_sector_boundary_distances,
    compute_and_save_segment_tables_plotly,
    make_mini_segment_layout,
    plot_mini_segment_on_circuit,
)
from f1_explorer.visualizations.short_runs import (
    _gear_colorscale,
    _save_interactive_driver_telemetry,
    _save_interactive_track_map,
    plot_flat_out,
    plot_speed_on_track,
    plot_time_distance_comparison,
)


def test_corner_speed_color_boundaries() -> None:
    assert _corner_speed_color(100) == CORNER_SPEED_COLORS["low"]
    assert _corner_speed_color(100.1) == CORNER_SPEED_COLORS["medium_low"]
    assert _corner_speed_color(150) == CORNER_SPEED_COLORS["medium_low"]
    assert _corner_speed_color(150.1) == CORNER_SPEED_COLORS["medium_high"]
    assert _corner_speed_color(200) == CORNER_SPEED_COLORS["medium_high"]
    assert _corner_speed_color(200.1) == CORNER_SPEED_COLORS["high"]
    assert _corner_speed_color(None) == CORNER_SPEED_COLORS["unavailable"]


def test_segment_tables_save_two_figures_when_session_fastest_is_missing() -> None:
    car_data = pd.DataFrame({
        "Distance": [0.0, 50.0, 100.0, 150.0],
        "Time": pd.to_timedelta([0, 1, 2, 3], unit="s"),
    })
    lap = MagicMock()
    lap.empty = False
    lap.LapTime = pd.Timedelta(90, unit='s')
    lap.get_car_data.return_value.add_distance.return_value = car_data
    session = MagicMock()
    session.drivers = ["1"]
    session.laps.pick_drivers.return_value.pick_fastest.return_value = lap
    session.laps.pick_fastest.return_value = None
    session.get_circuit_info.return_value.corners = pd.DataFrame({
        "Distance": [100.0], "Number": [1],
    })
    session.get_driver.return_value.Abbreviation = "AAA"

    with patch("f1_explorer.visualizations.segment_analysis.save_plotly_batch") as save:
        compute_and_save_segment_tables_plotly(
            session, "plots/corners", [0.0, 100.0, 200.0], MagicMock(),
        )

    save.assert_called_once()
    figures, paths = save.call_args.args[:2]
    assert len(figures) == 2
    assert paths == ["plots/corners_durations.png", "plots/corners_ranks.png"]
    assert save.call_args.kwargs == {"width": 1920, "height": 1080}


def test_sector_boundary_distances_interpolate_fastest_lap_telemetry() -> None:
    telemetry = pd.DataFrame({
        "Time": pd.to_timedelta([0, 20, 40, 60, 80, 100], unit="s"),
        "Distance": [0.0, 1000.0, 2000.0, 3000.0, 4000.0, 5000.0],
    })
    lap = SimpleNamespace(
        Sector1Time=pd.to_timedelta(30, unit="s"),
        Sector2Time=pd.to_timedelta(40, unit="s"),
    )
    assert _sector_boundary_distances(lap, telemetry) == [1500.0, 3500.0]


def test_structured_sector_markers_use_last_saved_mini_segment_boundary() -> None:
    boundaries = [
        SeparatorBoundary(200.0, 0, 6), SeparatorBoundary(350.0, 0, 7),
        SeparatorBoundary(500.0, 1, 2),
    ]
    assert _structured_sector_boundary_distances(boundaries) == {0: 350.0, 1: 500.0}


def test_mini_segment_layout_drops_non_positive_separators() -> None:
    layout = make_mini_segment_layout(
        MagicMock(), MagicMock(), {},
        [{"distance": 0.0, "sector": 0, "segment": 1}, -5.0, SeparatorBoundary(120.0, 0, 2)],
        end_distance_m=200.0,
    )
    assert layout.distances == [0.0, 120.0, 200.0]
    assert [boundary.distance for boundary in layout.separator_boundaries] == [120.0]


@pytest.mark.parametrize("separators,expected", [
    ([SeparatorBoundary(120, 0, 1)], [0, 120, 200]),
    ([80, 300], [0, 80, 200]),
    ([200, SeparatorBoundary(300, 1, 2)], [0, 105, 200]),
    ([], [0, 105, 200]),
])
def test_mini_segment_layout_uses_corner_offsets_only_as_fallback(separators, expected):
    circuit = SimpleNamespace(corners=pd.DataFrame({"Number": [1], "Distance": [100]}))
    layout = make_mini_segment_layout(circuit, MagicMock(), {"1": [-120, 5, 150]}, separators, end_distance_m=200)
    assert layout.distances == expected
    assert layout.fallback_source == ("fallback_corners" if 105 in expected else None)
    assert all(0 < boundary.distance < 200 for boundary in layout.separator_boundaries)


def test_mini_segment_layout_projects_structured_boundaries_to_distances() -> None:
    layout = make_mini_segment_layout(
        MagicMock(), MagicMock(), {}, [SeparatorBoundary(100.0, 0, 1), SeparatorBoundary(300.0, 1, 2)],
        end_distance_m=400.0,
    )
    assert layout.distances == [0.0, 100.0, 300.0, 400.0]
    assert layout.separator_boundaries[1].sector == 1


def test_sector_marker_keeps_identity_and_ignores_bad_distance_tail(tmp_path):
    telemetry = pd.DataFrame({
        "Distance": [0., 100., 200., np.nan, -1.],
        "X": [0., 10., 20., 30., 40.],
        "Y": [0., 1., 2., 3., 4.],
    })
    layout = make_mini_segment_layout(
        MagicMock(), MagicMock(), {}, [SeparatorBoundary(150., 1, 2)], end_distance_m=200.,
    )
    with patch("f1_explorer.visualizations.segment_analysis.save_matplotlib") as save:
        plot_mini_segment_on_circuit(
            MagicMock(), MagicMock(), layout, "mini_segments", show_sector_boundaries=True,
            fastest_lap=SimpleNamespace(Driver="VER"), telemetry=telemetry, output_dir=tmp_path,
        )
    figure = save.call_args.args[0]
    try:
        marker = figure.axes[0].texts[-1]
        assert marker.get_text() == "S2→S3"
        assert marker.xy == (15., 1.5)
    finally:
        plt.close(figure)


def test_mini_segment_map_reuses_supplied_fastest_telemetry(tmp_path: Path) -> None:
    telemetry = pd.DataFrame({
        "Distance": [0.0, 100.0, 200.0],
        "X": [0.0, 100.0, 200.0],
        "Y": [1.0, 2.0, 3.0],
    })
    lap = SimpleNamespace(Driver="VER", get_telemetry=lambda: pytest.fail("must reuse telemetry"))
    session = SimpleNamespace(
        laps=SimpleNamespace(pick_fastest=lambda: pytest.fail("must reuse lap")),
        get_circuit_info=lambda: None,
    )
    layout = make_mini_segment_layout(
        MagicMock(), MagicMock(), {}, [], end_distance_m=200,
    )
    assert layout.distances == [0.0, 200.0]
    with patch("f1_explorer.visualizations.segment_analysis.save_matplotlib") as save:
        plot_mini_segment_on_circuit(
            session, MagicMock(), layout, "mini_segments",
            fastest_lap=lap, telemetry=telemetry, output_dir=tmp_path,
        )
    figure = save.call_args.args[0]
    try:
        np.testing.assert_allclose(figure.axes[0].lines[0].get_xdata(), telemetry.X)
        np.testing.assert_allclose(figure.axes[0].lines[0].get_ydata(), telemetry.Y)
    finally:
        plt.close(figure)


def test_mini_segment_map_uses_structured_markers_instead_of_fastest_lap_times(tmp_path: Path) -> None:
    telemetry = pd.DataFrame({
        "Distance": [0.0, 100.0, 200.0, 300.0, 400.0],
        "X": [0.0, 100.0, 200.0, 300.0, 400.0],
        "Y": [0.0, 0.0, 0.0, 0.0, 0.0],
    })
    telemetry.add_distance = lambda: telemetry
    lap = SimpleNamespace(
        Driver="VER", Sector1Time=pd.to_timedelta(15, unit="s"), Sector2Time=pd.to_timedelta(15, unit="s"),
        get_telemetry=lambda: telemetry,
    )
    session = SimpleNamespace(laps=SimpleNamespace(pick_fastest=lambda: lap))
    with patch("f1_explorer.visualizations.segment_analysis.save_matplotlib") as save:
        plot_mini_segment_on_circuit(
            session, MagicMock(), [0.0, 200.0, 400.0], "mini_segments",
            separator_boundaries=[
                SeparatorBoundary(200.0, 0, 7), SeparatorBoundary(400.0, 1, 3)
            ],
            output_dir=tmp_path,
            show_sector_boundaries=True,
        )
    figure = save.call_args.args[0]
    try:
        marker_x = [float(offset[0]) for collection in figure.axes[0].collections for offset in collection.get_offsets()]
        assert marker_x == [200.0, 400.0]
    finally:
        plt.close(figure)


def test_mini_segment_map_skips_sparse_empty_interval(tmp_path: Path) -> None:
    telemetry = pd.DataFrame({
        "Distance": [0.0, 100.0, 200.0],
        "X": [0.0, 100.0, 200.0],
        "Y": [0.0, 0.0, 0.0],
    })
    telemetry.add_distance = lambda: telemetry
    lap = SimpleNamespace(Driver="VER", get_telemetry=lambda: telemetry)
    session = SimpleNamespace(laps=SimpleNamespace(pick_fastest=lambda: lap))

    with patch("f1_explorer.visualizations.segment_analysis.save_matplotlib") as save:
        plot_mini_segment_on_circuit(
            session, MagicMock(), [0.0, 50.0, 60.0, 200.0], "mini_segments",
            output_dir=tmp_path,
        )

    figure = save.call_args.args[0]
    try:
        assert figure.axes[0].texts
    finally:
        plt.close(figure)


def test_corner_segment_colors_use_interpolated_fastest_lap_speed() -> None:
    telemetry = pd.DataFrame({
        "Distance": [0.0, 100.0, 200.0, 300.0, 400.0],
        "Speed": [50.0, 100.0, 150.0, 200.0, 250.0],
    })
    colors = _corner_segment_colors(
        telemetry,
        [100.0, 200.0, 300.0],
        [0.0, 100.0, 200.0, 300.0, 400.0],
    )

    assert colors == [
        CORNER_SPEED_COLORS["low"],
        CORNER_SPEED_COLORS["medium_low"],
        CORNER_SPEED_COLORS["medium_high"],
        CORNER_SPEED_COLORS["unavailable"],
    ]


def test_summary_scatter_values_and_interactive_report(tmp_path):
    from f1_explorer.visualizations import short_runs
    from f1_explorer.visualizations.report import SessionReport

    telemetry = pd.DataFrame({
        "Throttle": [100, 100, 0], "Distance": [0, 50, 100],
        "Time": pd.to_timedelta([0, 1, 2], unit="s"), "Speed": [200, 300, 250],
    })
    lap = SimpleNamespace(Driver="VER", Team="Red Bull", TyreLife=3,
                          LapTime=pd.to_timedelta(90, unit="s"), telemetry=telemetry,
                          get_car_data=lambda: telemetry)
    laps = MagicMock()
    laps.DriverNumber.unique.return_value = np.array(["1"])
    laps.__getitem__.return_value = laps
    laps.pick_drivers.return_value = laps
    laps.sort_values.return_value = laps
    laps.pick_fastest.return_value = lap
    laps.empty = False
    laps.__len__.return_value = 1
    laps.iloc = pd.DataFrame({
        "Sector1Time": [pd.to_timedelta(29, unit="s")],
        "Sector2Time": [pd.to_timedelta(30, unit="s")],
        "Sector3Time": [pd.to_timedelta(30, unit="s")],
    }).iloc
    laps.Driver = pd.Series(["VER"])
    laps.Team = pd.Series(["Red Bull"])
    session = SimpleNamespace(laps=laps, drivers=["1"], name="Qualifying",
                              event=SimpleNamespace(EventName="Test"))
    cases = [
        (short_runs.plot_speed_and_laptime, 300, 90),
        (short_runs.plot_tyre_age_and_laptime, 3, 90),
        (short_runs.plot_flat_out, 100, 100),
        (short_runs.plot_ideal_best, 90, 89),
        (short_runs.plot_ideal_best_diff, -1, 89),
    ]
    report = SessionReport(session, tmp_path / "images", report_dir=tmp_path / "reports")
    with (
        report,
        patch("fastf1.plotting.get_team_color", return_value="blue"),
        patch("plotly.graph_objects.Figure.write_image", autospec=True,
              side_effect=lambda figure, path, **kwargs: Path(path).touch()),
    ):
        for plot, x, y in cases:
            plot(session, MagicMock(), output_dir=tmp_path / "images")
            item = list(report._items.values())[-1]
            assert item.figure_json is not None
            figure = json.loads(item.figure_json)
            assert figure["data"][0]["x"] == [x]
            assert figure["data"][0]["y"] == [y]
            assert "[" in figure["layout"]["xaxis"]["title"]["text"]
            assert "[" in figure["layout"]["yaxis"]["title"]["text"]
        html = report.write().read_text()
    assert html.count('class="plotly-container') == 5
    assert '<img ' not in html


def test_flat_out_skips_zero_distance_laps_without_runtime_warning():
    telemetry = pd.DataFrame({
        "Throttle": [100, 100],
        "Distance": [0.0, 0.0],
        "Time": pd.to_timedelta([0, 1], unit="s"),
    })
    lap = SimpleNamespace(telemetry=telemetry)
    driver_laps = MagicMock()
    driver_laps.pick_fastest.return_value = lap
    laps = MagicMock()
    laps.DriverNumber.unique.return_value = np.array(["1"])
    laps.pick_drivers.return_value = driver_laps
    session = SimpleNamespace(laps=laps)

    with (
        warnings.catch_warnings(),
        patch("f1_explorer.visualizations.short_runs._save_summary_scatter") as save,
    ):
        warnings.simplefilter("error", RuntimeWarning)
        plot_flat_out(session, MagicMock())

    save.assert_called_once()


@pytest.mark.parametrize("telemetry", [
    None,
    pd.DataFrame(),
    pd.DataFrame({"Throttle": [100, 100], "Time": pd.to_timedelta([0, 1], unit="s")}),
    pd.DataFrame({"Throttle": [100, 100], "Distance": [0, 100], "Time": [0, 0]}),
    pd.DataFrame({"Throttle": [100, np.nan], "Distance": [0, 100],
                  "Time": pd.to_timedelta([0, 1], unit="s")}),
])
def test_flat_out_skips_unavailable_or_invalid_telemetry(telemetry):
    lap = SimpleNamespace(telemetry=telemetry)
    laps = MagicMock()
    laps.DriverNumber.unique.return_value = np.array(["1"])
    laps.pick_drivers.return_value.pick_fastest.return_value = lap
    session = SimpleNamespace(laps=laps)

    with patch("f1_explorer.visualizations.short_runs._save_summary_scatter") as save:
        plot_flat_out(session, MagicMock())

    fig = save.call_args.args[0]
    assert fig.data == ()


def test_speed_on_track_uses_colored_line_collection_and_vertical_colorbar() -> None:
    telemetry = pd.DataFrame(
        {
            "X": [0.0, 10.0, 20.0],
            "Y": [0.0, 5.0, 0.0],
            "Speed": [100.0, 150.0, 120.0],
        }
    )
    lap = SimpleNamespace(
        Driver="VER",
        get_telemetry=lambda: telemetry,
    )
    selection = MagicMock()
    selection.pick_fastest.return_value = lap
    laps = MagicMock()
    laps.pick_drivers.return_value = selection
    session = SimpleNamespace(
        drivers=["1"],
        laps=laps,
        event=SimpleNamespace(year=2026, RoundNumber=1, Location="Test"),
        name="Qualifying",
    )

    with (
        patch("f1_explorer.visualizations.short_runs.save_matplotlib") as save,
        patch("f1_explorer.visualizations.short_runs.save_plotly") as save_plotly,
    ):
        plot_speed_on_track(session, MagicMock(), output_dir=Path("plots"))

    figure = save.call_args.args[0]
    try:
        assert any(isinstance(collection, LineCollection) for collection in figure.axes[0].collections)
        assert len(figure.axes) == 2
        assert figure.axes[1].get_ylabel() == "Speed"
    finally:
        plt.close(figure)
    interactive = save_plotly.call_args.args[0]
    assert [trace.name for trace in interactive.data] == ["VER"]
    assert interactive.layout.meta["f1ExplorerKind"] == "trackMap"
    assert save_plotly.call_args.args[1] == Path("plots/speed_on_track.png")


def test_interactive_shift_map_driver_dropdown_uses_session_speed_order() -> None:
    telemetry = pd.DataFrame(
        {
            "X": [0.0, 10.0, 20.0],
            "Y": [0.0, 5.0, 0.0],
            "nGear": [2, 4, 6],
        }
    )
    track_data = {
        "2": (SimpleNamespace(Driver="HAM"), telemetry),
        "1": (SimpleNamespace(Driver="VER"), telemetry),
    }

    class QuickLaps:
        empty = False
        DriverNumber = pd.Series(["1", "2"])

        def sort_values(self, by):
            return self

    session = SimpleNamespace(
        laps=SimpleNamespace(pick_quicklaps=lambda: QuickLaps()),
        event=SimpleNamespace(EventName="GP", year=2026),
        name="Qualifying",
    )

    with patch("f1_explorer.visualizations.short_runs.save_plotly") as save:
        _save_interactive_track_map(
            session,
            MagicMock(),
            track_data,
            key="shift_on_track",
            value_key="nGear",
            value_label="Gear",
            colorscale=_gear_colorscale(),
            color_range=(0.5, 8.5),
            colorbar_ticks=list(range(1, 9)),
            output_dir=Path("plots"),
        )

    figure = save.call_args.args[0]
    assert [trace.name for trace in figure.data] == ["VER", "HAM"]
    assert [trace.visible for trace in figure.data] == [True, False]
    assert [button.label for button in figure.layout.updatemenus[0].buttons] == ["VER", "HAM"]
    assert save.call_args.args[1] == Path("plots/shift_on_track.png")


def test_interactive_driver_telemetry_is_ordered_by_fastest_session_lap() -> None:
    def make_car_data(offset: float):
        car_data = SimpleNamespace(
            Distance=pd.Series([0.0, 100.0]),
            Speed=pd.Series([200.0 + offset, 250.0 + offset]),
            Throttle=pd.Series([50.0, 100.0]),
            Brake=pd.Series([0.0, 1.0]),
        )
        car_data.add_distance = lambda: car_data
        return car_data

    laps_by_driver = {}
    for driver_number, driver_name, lap_time, offset in (
        ("1", "VER", 80.0, 0.0),
        ("2", "HAM", 82.0, 10.0),
    ):
        laps_by_driver[driver_number] = SimpleNamespace(
            Driver=driver_name,
            DriverNumber=driver_number,
            Team="Team",
            LapTime=pd.to_timedelta(lap_time, unit="s"),
            get_car_data=lambda offset=offset: make_car_data(offset),
        )

    class QuickLaps:
        empty = False
        DriverNumber = pd.Series(["1", "2"])

        def sort_values(self, by):
            return self

        def unique(self):
            return self.DriverNumber.unique()

    class Laps:
        def pick_quicklaps(self):
            return QuickLaps()

        def pick_drivers(self, driver_number):
            selection = MagicMock()
            selection.pick_fastest.return_value = laps_by_driver[str(driver_number)]
            return selection

    session = SimpleNamespace(
        laps=Laps(),
        event=SimpleNamespace(EventName="GP", year=2026),
        name="Practice 1",
        get_circuit_info=lambda: SimpleNamespace(corners=pd.DataFrame()),
    )

    with (
        patch("fastf1.plotting.get_team_color", return_value="blue"),
        patch("f1_explorer.visualizations.short_runs.save_plotly") as save,
    ):
        _save_interactive_driver_telemetry(
            session,
            MagicMock(),
            key="throttle",
            label="Throttle [%]",
            value_func=lambda data: data.Throttle,
            title="Throttle",
            output_dir=Path("plots"),
        )

    figure = save.call_args.args[0]
    assert [trace.name for trace in figure.data] == ["VER", "HAM"]
    assert save.call_args.args[1] == Path("plots/throttle.png")


def test_standalone_time_delta_uses_endpoint_times_for_disjoint_distances(tmp_path: Path) -> None:
    laps_by_driver = {}
    lap_times = pd.to_timedelta([80, 82], unit="s")
    for number, name, lap_time, distances, seconds in (
        ("1", "VER", lap_times[0], [5.0, 20.0], [1, 4]),
        ("2", "HAM", lap_times[1], [25.0, 35.0], [2, 4]),
    ):
        data = MagicMock()
        data.add_distance.return_value = pd.DataFrame({
            "Distance": distances,
            "Time": pd.to_timedelta(seconds, unit="s"),
        })
        laps_by_driver[number] = SimpleNamespace(
            Driver=name, LapTime=lap_time, get_car_data=lambda data=data: data,
        )
    quicklaps = pd.DataFrame({"DriverNumber": ["1", "2"], "LapTime": lap_times})
    session = SimpleNamespace(
        laps=SimpleNamespace(
            pick_quicklaps=lambda: quicklaps,
            pick_drivers=lambda number: SimpleNamespace(pick_fastest=lambda: laps_by_driver[number]),
        ),
        event=SimpleNamespace(EventName="GP", year=2026),
        name="Qualifying",
        get_circuit_info=lambda: SimpleNamespace(corners=pd.DataFrame(columns=["Distance"])),
    )

    with (
        patch("f1_explorer.visualizations.short_runs.save_matplotlib") as save_static,
        patch("f1_explorer.visualizations.short_runs.save_plotly") as save_interactive,
    ):
        plot_time_distance_comparison(session, MagicMock(), output_dir=tmp_path)

    save_static.assert_called_once()
    save_interactive.assert_called_once()
    static, static_path, _ = save_static.call_args.args
    interactive, interactive_path, _ = save_interactive.call_args.args
    assert static_path == tmp_path / "time_distance_delta" / "1_.png"
    assert interactive_path == tmp_path / "time_distance_delta.png"

    lines, labels = static.axes[0].get_legend_handles_labels()
    assert labels == [trace.name for trace in interactive.data] == ["VER (FASTEST)", "HAM"]
    # VER interpolates to [1, 1, 2, 3] on the [0, 5, 10, 15] grid; HAM's
    # disjoint [25, 35] range clamps to its first time (2 s) at every point.
    for line, trace, delta in zip(lines, interactive.data, ([0, 0, 0, 0], [1, 1, 0, -1]), strict=True):
        np.testing.assert_array_equal(line.get_xdata(), [0, 5, 10, 15])
        np.testing.assert_array_equal(trace.x, [0, 5, 10, 15])
        np.testing.assert_array_equal(line.get_ydata(), delta)
        np.testing.assert_array_equal(trace.y, delta)


def test_standalone_time_delta_group_and_session_references_differ(tmp_path: Path) -> None:
    lap_times = pd.to_timedelta([80, 85, 90, 95, 100, 105, 110], unit="s")
    laps_by_driver = {}
    for number, lap_time, distances, seconds in (
        ("1", lap_times[0], [0.0, 20.0], [0, 4]),
        ("2", lap_times[1], [0.0, 20.0], [0, 4]),
        ("3", lap_times[2], [0.0, 20.0], [0, 4]),
        ("4", lap_times[3], [0.0, 20.0], [0, 4]),
        ("5", lap_times[4], [0.0, 20.0], [0, 4]),
        ("6", lap_times[5], [0.0, 20.0], [0, 4]),
        ("7", lap_times[6], [0.0, 5.0], [0, 1]),
    ):
        data = MagicMock()
        data.add_distance.return_value = pd.DataFrame({
            "Distance": distances,
            "Time": pd.to_timedelta(seconds, unit="s"),
        })
        laps_by_driver[number] = SimpleNamespace(
            Driver=f"DR{number}", LapTime=lap_time, get_car_data=lambda data=data: data,
        )
    quicklaps = pd.DataFrame({"DriverNumber": list(laps_by_driver), "LapTime": lap_times})
    session = SimpleNamespace(
        laps=SimpleNamespace(
            pick_quicklaps=lambda: quicklaps,
            pick_drivers=lambda number: SimpleNamespace(pick_fastest=lambda: laps_by_driver[str(number)]),
        ),
        event=SimpleNamespace(EventName="GP", year=2026),
        name="Qualifying",
        get_circuit_info=lambda: SimpleNamespace(corners=pd.DataFrame(columns=["Distance"])),
    )

    with (
        patch("f1_explorer.visualizations.short_runs.save_matplotlib") as save_static,
        patch("f1_explorer.visualizations.short_runs.save_plotly") as save_interactive,
    ):
        plot_time_distance_comparison(session, MagicMock(), output_dir=tmp_path)

    assert save_static.call_count == 2
    save_interactive.assert_called_once()
    static_by_path = {call.args[1]: call.args[0] for call in save_static.call_args_list}
    group_one = static_by_path[tmp_path / "time_distance_delta" / "1_.png"]
    group_two = static_by_path[tmp_path / "time_distance_delta" / "6_.png"]
    assert "DR1" in group_one.axes[0].get_title()
    assert "DR6" in group_two.axes[0].get_title()

    interactive = save_interactive.call_args.args[0]
    assert "DR1" in interactive.layout.title.text
    assert "DR6" not in interactive.layout.title.text
    assert [trace.name for trace in interactive.data] == (
        ["DR1 (FASTEST)"] + [f"DR{number}" for number in range(2, 8)]
    )
    # DR7 ends at 5 m, so every grid point beyond it clamps to its last time.
    dr7 = interactive.data[6]
    np.testing.assert_array_equal(dr7.x, [0, 5, 10, 15])
    np.testing.assert_array_equal(dr7.y, [0, 0, -1, -2])

    group_two_lines, group_two_labels = group_two.axes[0].get_legend_handles_labels()
    assert group_two_labels == ["DR6 (FASTEST)", "DR7"]
    np.testing.assert_array_equal(group_two_lines[1].get_ydata(), [0, 0, -1, -2])


def test_standalone_time_delta_skips_laps_without_two_distance_points(tmp_path: Path) -> None:
    data = MagicMock()
    data.add_distance.return_value = pd.DataFrame({
        "Distance": pd.Series(dtype=float),
        "Time": pd.Series(dtype="timedelta64[ns]"),
    })
    lap = SimpleNamespace(
        Driver="VER", LapTime=pd.Timedelta(80, unit="s"), get_car_data=lambda: data,
    )
    session = SimpleNamespace(
        laps=SimpleNamespace(
            pick_quicklaps=lambda: pd.DataFrame({
                "DriverNumber": ["1"], "LapTime": [pd.Timedelta(80, unit="s")],
            }),
            pick_drivers=lambda number: SimpleNamespace(pick_fastest=lambda: lap),
        ),
        event=SimpleNamespace(EventName="GP", year=2026),
        name="Qualifying",
        get_circuit_info=lambda: SimpleNamespace(corners=pd.DataFrame(columns=["Distance"])),
    )

    with (
        patch("f1_explorer.visualizations.short_runs.save_matplotlib") as save_static,
        patch("f1_explorer.visualizations.short_runs.save_plotly") as save_interactive,
    ):
        plot_time_distance_comparison(session, MagicMock(), output_dir=tmp_path)

    save_static.assert_not_called()
    save_interactive.assert_not_called()
