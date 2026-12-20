from types import SimpleNamespace
from unittest.mock import patch
import warnings

import pandas as pd
import pytest

from f1_explorer.visualizations.practice_comparison import _valid, make_practice_best, make_practice_speed


def _session(with_team=True):
    data = {
        "Driver": ["AAA", "BBB"],
        "IsAccurate": [True, True],
        "Deleted": [False, False],
        "LapTime": pd.to_timedelta([90.0, 91.0], unit="s"),
        "Sector1Time": pd.to_timedelta([30.0, 30.5], unit="s"),
        "Sector2Time": pd.to_timedelta([30.0, 30.5], unit="s"),
        "Sector3Time": pd.to_timedelta([30.0, 30.0], unit="s"),
        "SpeedFL": [320.0, 315.0], "SpeedI1": [300.0, 295.0],
        "SpeedI2": [280.0, 275.0], "SpeedST": [330.0, 325.0],
    }
    if with_team:
        data["Team"] = ["Team A", "Team B"]
    return SimpleNamespace(laps=pd.DataFrame(data), name="Practice 1")


def _team_colors():
    colors = {"Team A": "#111111", "Team B": "#222222"}
    return patch("fastf1.plotting.get_team_color", side_effect=lambda team, session: colors[team])


def test_practice_best_labels_are_horizontal_and_colored():
    with _team_colors():
        figure = make_practice_best(_session())
    assert figure.data[0].textangle == 0
    assert figure.data[1].textangle == 0
    assert "<br>" in figure.data[0].text[0]
    for button in figure.layout.updatemenus[0].buttons:
        assert all("<br>" in label for labels in button.args[0]["text"][:2] for label in labels)
    assert list(figure.data[0].marker.color) == ["#111111", "#222222"]


def test_practice_speed_uses_padded_nonzero_ranges_and_team_colors():
    with _team_colors():
        figure = make_practice_speed(_session())
    assert list(figure.layout.yaxis.range) == [310.0, 325.0]
    assert list(figure.data[0].marker.color) == ["#111111", "#222222"]
    for button in figure.layout.updatemenus[0].buttons:
        assert button.args[1]["yaxis.range"] is not None
        assert button.args[1]["yaxis.autorange"] is False


@pytest.mark.parametrize("make_figure", [make_practice_best, make_practice_speed])
def test_missing_team_column_keeps_both_drivers_without_color_lookup(make_figure):
    with _team_colors() as lookup:
        bars = make_figure(_session(with_team=False)).data[0]
    lookup.assert_not_called()
    assert list(bars.x) == ["AAA", "BBB"]
    assert list(bars.marker.color) == ["gray", "gray"]


@pytest.mark.parametrize("make_figure", [make_practice_best, make_practice_speed])
def test_failed_color_lookup_only_grays_the_unknown_team(make_figure):
    session = _session()
    session.laps.loc[1, "Team"] = "Unknown"
    with _team_colors() as lookup:
        bars = make_figure(session).data[0]
    lookup.assert_any_call("Unknown", session)
    assert list(bars.x) == ["AAA", "BBB"]
    assert list(bars.marker.color) == ["#111111", "gray"]


@pytest.mark.parametrize("make_figure", [make_practice_best, make_practice_speed])
def test_empty_laps_have_no_bars_or_color_lookup(make_figure):
    session = _session()
    session.laps = session.laps.iloc[:0]
    with _team_colors() as lookup:
        bars = make_figure(session).data[0]
    lookup.assert_not_called()
    assert list(bars.x) == []
    assert list(bars.y) == []


def test_practice_valid_filter_handles_nullable_object_flags_without_future_warning():
    laps = pd.DataFrame({
        "IsAccurate": pd.Series([True, None, True], dtype=object),
        "Deleted": pd.Series([False, None, True], dtype=object),
    })
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        result = _valid(laps)
    assert len(result) == 1


@pytest.mark.parametrize("make_figure", [make_practice_best, make_practice_speed])
def test_no_columns_or_accuracy_flag_gives_empty_comparison(make_figure):
    for laps in (pd.DataFrame(), _session().laps.drop(columns="IsAccurate")):
        figure = make_figure(SimpleNamespace(laps=laps))
        assert list(figure.data[0].x) == []


def test_missing_measurements_only_empty_the_affected_choices():
    session = _session(with_team=False)
    session.laps = session.laps.drop(columns=["Sector1Time", "SpeedI1"])
    session.laps.loc[0, "SpeedFL"] = float("inf")
    best = make_practice_best(session)
    assert list(best.data[0].y) == [90, 91]
    assert best.layout.updatemenus[0].buttons[1].args[0]["y"][0] == []
    speed = make_practice_speed(session)
    assert list(speed.data[0].y) == [315]
    assert list(speed.data[1].y) == []
    assert list(speed.data[2].y) == [280, 275]
