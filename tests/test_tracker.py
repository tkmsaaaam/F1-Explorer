"""Tests for season handling in the live tracker."""

import logging

import pytest

from f1_explorer import constants
from tracker import plotter
from tracker.domain.lap import Lap
from tracker.tracking import Config, Race


def _race(tmp_path):
    return Race(Config(logging.getLogger(__name__), str(tmp_path)))


def _timing(timestamp):
    return str(["TimingData", {"Lines": {"4": {"Position": "1"}}}, timestamp])


def test_known_season_uses_its_own_driver_table():
    assert plotter.set_style(1, 2025)["label"] == "VER"
    assert plotter.set_style(1, 2026)["label"] == "NOR"
    assert plotter.set_style(1, 2026)["color"] == constants.team_color[2026][1]
    assert plotter.set_style(22, 2025)["linestyle"] == "dashed"
    assert plotter.set_style(87, 2025)["label"] == plotter.set_style(87, 2026)["label"] == "BEA"


@pytest.mark.parametrize(("number", "year"), [(4, 2027), (4, None), (99, 2026)])
def test_unknown_season_or_car_uses_defaults(number, year):
    assert plotter.set_style(number, year) == {
        "color": "#808080", "linestyle": "solid", "label": f"#{number}", "linewidth": "1"}


def test_year_follows_the_message_timestamps(tmp_path):
    race = _race(tmp_path)
    assert race.get_year() is None
    race.handle(_timing("2025-11-30T15:04:45.674Z"))
    assert race.get_year() == 2025
    race.handle(_timing("2027-03-07T04:00:00.1383805Z"))
    assert race.get_year() == 2027


@pytest.mark.parametrize("message", [
    str(["Heartbeat", {}]), str(["Heartbeat", {}, "invalid"]), str(["Heartbeat", {}, 5]), "not json"])
def test_invalid_timestamp_keeps_the_last_year(tmp_path, message):
    race = _race(tmp_path)
    race.handle(_timing("2025-11-30T15:04:45.674Z"))
    race.handle(message)
    assert race.get_year() == 2025


def test_gap_to_leader_and_interval_ahead_are_stored_separately(tmp_path):
    race = _race(tmp_path)
    race.handle(str(["TimingData", {"Lines": {"4": {
        "GapToLeader": "+10.5", "IntervalToPositionAhead": {"Value": "+1.2"}}}}, "2025-11-30T15:04:45.674Z"]))
    lap = race.get_max_lap(4)
    assert (lap.get_gap_to_top(), lap.get_gap_to_ahead()) == (10.5, 1.2)


def test_weather_without_a_valid_timestamp_is_skipped(tmp_path):
    race = _race(tmp_path)
    race.handle(str(["WeatherData", {"AirTemp": "20.0"}, ""]))
    assert race.get_weather_map() == {}
    race.handle(str(["WeatherData", {"AirTemp": "21.5"}, "2025-11-30T15:04:45.674Z"]))
    (weather,) = race.get_weather_map().values()
    assert weather.get_air_temp() == 21.5


@pytest.mark.parametrize("year", [2025, 2027, None])
def test_all_driver_plots_are_saved_for_any_year(tmp_path, monkeypatch, year):
    monkeypatch.setattr(plotter, "images_path", str(tmp_path))
    laps = {4: {1: Lap(90.0), 2: Lap(89.5)}}
    plotter.plot_gap_to_top(laps, "top", 30, year)
    plotter.plot_gap_to_ahead(laps, "ahead", 6, year)
    plotter.plot_positions(laps, "position", year)
    plotter.plot_laptime(laps, "laptime", 7, year)
    assert {path.name for path in tmp_path.iterdir()} == {
        "top.png", "top_30.png", "ahead.png", "ahead_6.png", "position.png", "laptime.png", "laptime_7.png"}
