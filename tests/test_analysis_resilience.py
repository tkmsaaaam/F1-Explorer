from unittest.mock import MagicMock

import pandas as pd
import pytest

from f1_explorer.config import Config
from f1_explorer.visualizations import segment_analysis


def test_circuit_info_failure_is_non_fatal(tmp_path):
    session = MagicMock()
    session.get_circuit_info.side_effect = AttributeError("add_marker_distance")
    log = MagicMock()

    assert segment_analysis.plot_segment_figures(session, MagicMock(), log, tmp_path) is None
    log.warning.assert_called_once()


@pytest.mark.parametrize("error", [ConnectionError("offline"), RuntimeError("invalid map")])
def test_circuit_dependent_charts_skip_when_metadata_fails(error):
    from f1_explorer.visualizations import race, short_runs

    session = MagicMock()
    session.get_circuit_info.side_effect = error
    log = MagicMock()
    race.speed_until_turn1(log, "unused.png", session)
    short_runs.plot_speed_distance(session, log)
    assert log.warning.call_count >= 2


def test_optional_circuit_metadata_preserves_telemetry_figure():
    from f1_explorer.visualizations.qualifying_telemetry import make_telemetry_comparison

    session = MagicMock()
    session.drivers = []
    session.get_circuit_info.side_effect = ConnectionError("offline")
    figure = make_telemetry_comparison(session)
    assert figure.layout.xaxis.title.text == "Distance [m]"
    session.get_circuit_info.assert_called_once()


def test_entrypoint_uses_last_finite_positive_distance(monkeypatch, tmp_path):
    session = MagicMock()
    session.get_circuit_info.return_value.corners = pd.DataFrame({"Distance": [0, 500, 500, 1234, 1400, float("nan")]})
    telemetry = pd.DataFrame({"Distance": [0, 500, float("nan"), 1234, float("nan"), -1]})
    load = MagicMock(return_value=telemetry)
    maps = MagicMock()
    tables = MagicMock()
    monkeypatch.setattr(segment_analysis, "lap_telemetry_without_driver_ahead", load)
    monkeypatch.setattr(segment_analysis, "plot_mini_segment_on_circuit", maps)
    monkeypatch.setattr(segment_analysis, "compute_and_save_segment_tables_plotly", tables)
    monkeypatch.setattr(segment_analysis, "prepare_segment_car_data", MagicMock(return_value={}))

    config = Config(2026, 1, "FP1", {}, [], [])
    segment_analysis.plot_segment_figures(session, config, MagicMock(), tmp_path)

    load.assert_called_once_with(session.laps.pick_fastest.return_value, add_distance=True)
    assert tables.call_args_list[0].args[2] == [0, 500, 1234]
    assert tables.call_args_list[1].args[2].distances == [0, 1234]
    for chart, table in zip(maps.call_args_list, tables.call_args_list, strict=True):
        assert chart.kwargs["output_dir"] == tmp_path
        assert chart.args[2] is table.args[2]
        assert chart.kwargs["telemetry"] is telemetry
