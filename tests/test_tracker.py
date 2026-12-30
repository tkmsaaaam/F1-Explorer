"""Tests for the live tracker."""

import logging

from tracker.tracking import Config, Race


def _race(tmp_path):
    return Race(Config(logging.getLogger(__name__), str(tmp_path)))


def test_gap_to_leader_and_interval_ahead_are_stored_separately(tmp_path):
    race = _race(tmp_path)
    race.handle(str(["TimingData", {"Lines": {"4": {
        "GapToLeader": "+10.5", "IntervalToPositionAhead": {"Value": "+1.2"}}}}, "2025-11-30T15:04:45.674Z"]))
    lap = race.get_max_lap(4)
    assert (lap.get_gap_to_top(), lap.get_gap_to_ahead()) == (10.5, 1.2)
