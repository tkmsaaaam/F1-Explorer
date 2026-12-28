"""Verify accurate-lap selection and robust sector-time minima."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from fastf1.core import Laps

import analyze_practice
import analyze_qualifying
from f1_explorer.visualizations import short_runs


def _laps():
    return Laps(pd.DataFrame({
        'DriverNumber': ['1', '1', '1', '2'],
        'Driver': ['AAA', 'AAA', 'AAA', 'BBB'],
        'Team': ['Team A', 'Team A', 'Team A', 'Team B'],
        'LapNumber': [1, 2, 3, 1],
        'IsAccurate': [True, True, False, True],
        'IsPersonalBest': [True, True, True, True],
        'LapTime': pd.to_timedelta([90, 90, 60, 95], unit='s'),
        'Sector1Time': pd.to_timedelta([29, 31, 20, 30], unit='s'),
        'Sector2Time': pd.to_timedelta([30, 28, 20, 32], unit='s'),
        'Sector3Time': pd.to_timedelta([33, 31, 20, 33], unit='s'),
    }))


def _figures(laps):
    session = SimpleNamespace(laps=laps, drivers=['2', '1'])
    result = []
    with patch.object(short_runs, 'save_plotly', side_effect=lambda figure, *args, **kwargs:
                      result.append(json.loads(figure.to_json()))), \
         patch('fastf1.plotting.get_team_color', return_value='blue'):
        short_runs.plot_ideal_best(session, MagicMock(), output_dir='unused')
        short_runs.plot_ideal_best_diff(session, MagicMock(), output_dir='unused')
    return result


def test_sector_minima_can_come_from_different_laps_and_preserve_driver_order():
    figures = _figures(_laps())
    assert [trace['name'] for trace in figures[0]['data']] == ['BBB', 'AAA']
    assert [(trace['x'], trace['y']) for trace in figures[0]['data']] == [([95.0], [95.0]), ([90.0], [88.0])]
    assert [(trace['x'], trace['y']) for trace in figures[1]['data']] == [([0.0], [95.0]), ([-2.0], [88.0])]
    assert [trace['marker']['color'] for trace in figures[0]['data']] == ['blue', 'blue']
    assert [trace['marker']['color'] for trace in figures[1]['data']] == ['blue', 'blue']
    assert figures[0]['layout']['xaxis']['title']['text'] == 'Best Lap Time [s]'
    assert figures[0]['layout']['yaxis']['title']['text'] == 'Ideal Lap Time (Sum of Best Sectors) [s]'
    assert figures[1]['layout']['xaxis']['title']['text'] == 'Ideal Lap Time - Best Lap Time [s]'
    assert figures[1]['layout']['yaxis']['title']['text'] == 'Ideal Lap Time (Sum of Best Sectors) [s]'


@pytest.mark.parametrize('column', ['IsAccurate', 'IsPersonalBest', 'LapTime'])
def test_missing_fastest_lap_inputs_leave_both_charts_empty(column):
    figures = _figures(_laps().drop(columns=column))
    assert [figure['data'] for figure in figures] == [[], []]


def test_sector_minima_and_fastest_lap_do_not_require_lap_numbers():
    figures = _figures(_laps().drop(columns='LapNumber'))
    assert [trace['y'] for trace in figures[0]['data']] == [[95.0], [88.0]]
    assert [trace['x'] for trace in figures[1]['data']] == [[0.0], [-2.0]]


def test_standalone_plots_keep_legacy_save_names():
    session = SimpleNamespace(laps=_laps(), drivers=['2', '1'])
    saved_paths = []
    with patch.object(short_runs, 'save_plotly', side_effect=lambda figure, path, *args, **kwargs:
                      saved_paths.append(path)), \
         patch('fastf1.plotting.get_team_color', return_value='blue'):
        short_runs.plot_ideal_best(session, MagicMock(), output_dir='unused')
        short_runs.plot_ideal_best_diff(session, MagicMock(), output_dir='unused')
    assert [path.name for path in saved_paths] == ['ideal_best.png', 'ideal_best_diff.png']


@pytest.mark.parametrize('row', [0, 1, 2])
def test_nat_sector_order_does_not_change_sector_minimum(row):
    laps = _laps()
    laps.loc[row, 'Sector1Time'] = pd.NaT
    figures = _figures(laps)
    expected = 90.0 if row == 0 else 88.0
    assert figures[0]['data'][1]['y'] == [expected]
    assert figures[1]['data'][1]['y'] == [expected]
    assert figures[1]['data'][1]['x'] == [expected - 90.0]


@pytest.mark.parametrize('bad_value', [pd.NaT, pd.to_timedelta(0, unit='s'), pd.to_timedelta(-1, unit='s')])
def test_driver_is_omitted_when_any_sector_has_no_positive_candidate(bad_value):
    laps = _laps()
    laps.loc[laps.DriverNumber == '1', 'Sector2Time'] = bad_value
    figures = _figures(laps)
    assert [trace['name'] for trace in figures[0]['data']] == ['BBB']
    assert [trace['name'] for trace in figures[1]['data']] == ['BBB']


@pytest.mark.parametrize('bad_value', [pd.NaT, pd.to_timedelta(0, unit='s'), pd.to_timedelta(-1, unit='s')])
def test_invalid_sector_values_do_not_replace_valid_minimum(bad_value):
    laps = _laps()
    laps.loc[0, 'Sector1Time'] = bad_value
    figures = _figures(laps)
    assert figures[0]['data'][1]['y'] == [90.0]


@pytest.mark.parametrize('condition', ['empty', 'no_fastest', 'inaccurate'])
def test_unavailable_driver_points_stay_absent(condition):
    laps = _laps()
    if condition == 'empty':
        laps = laps.iloc[0:0]
    elif condition == 'no_fastest':
        laps['IsPersonalBest'] = False
    else:
        laps['IsAccurate'] = False
    figures = _figures(laps)
    assert [figure['data'] for figure in figures] == [[], []]


@pytest.mark.parametrize('entrypoint', [analyze_practice, analyze_qualifying])
def test_entrypoint_ideal_best_pair_uses_one_aggregate_for_both_charts(entrypoint, monkeypatch, tmp_path):
    laps = _laps()
    event = MagicMock(year=2026, RoundNumber=1, EventName='Test GP')
    event.__getitem__.side_effect = lambda key: getattr(event, key)
    session = SimpleNamespace(laps=laps, drivers=['2', '1'], event=event)
    config = MagicMock()
    config.get_session.return_value = 'FP1' if entrypoint is analyze_practice else 'Q'
    config.get_year.return_value = 2026
    config.get_round.return_value = 1
    log = MagicMock()

    for name in ('plot_lap_number_by_timing', 'plot_laptime', 'plot_laptime_by_timing',
                 'plot_laptime_by_lap_number'):
        monkeypatch.setattr(entrypoint.run_volume, name, MagicMock())
    if entrypoint is analyze_qualifying:
        monkeypatch.setattr(entrypoint, 'qualifying_periods', lambda *_args, **_kwargs: None)
        monkeypatch.setattr(entrypoint.qualifying_attack, 'execute', MagicMock())
    for name in ('plot_flat_out', 'plot_speed_and_laptime', 'plot_tyre_age_and_laptime'):
        monkeypatch.setattr(entrypoint.short_runs, name, MagicMock())
    if entrypoint is analyze_practice:
        monkeypatch.setattr(entrypoint.long_runs, 'plot_by_tyre_age_and_tyre', MagicMock())
        monkeypatch.setattr(entrypoint.long_runs, 'execute_tire_pace_trend', MagicMock())
        for name in ('make_practice_best', 'make_practice_speed', 'make_telemetry_comparison',
                     'make_track_map_comparison'):
            monkeypatch.setattr(entrypoint, name, MagicMock())
    else:
        for name in ('make_qualifying_best', 'make_qualifying_speed',
                     'make_qualifying_telemetry', 'make_qualifying_track_map'):
            monkeypatch.setattr(entrypoint, name, MagicMock())
    monkeypatch.setattr(entrypoint.weather, 'execute', MagicMock())

    saved = []
    monkeypatch.setattr(short_runs, 'save_plotly', lambda figure, path, *_args, **_kwargs: saved.append((figure, path)))
    color_lookup = MagicMock(side_effect=lambda team, *_args: {'Team A': 'red', 'Team B': 'blue'}[team])
    monkeypatch.setattr('fastf1.plotting.get_team_color', color_lookup)
    monkeypatch.setattr(entrypoint, 'save_plotly', MagicMock())

    entrypoint._figures(session, config, log, tmp_path)

    assert [path for _, path in saved] == [tmp_path / 'ideal_best.png', tmp_path / 'ideal_best_diff.png']
    ideal, difference = [figure for figure, _ in saved]
    assert [trace.name for trace in ideal.data] == ['BBB', 'AAA']
    assert [trace.name for trace in difference.data] == ['BBB', 'AAA']
    assert [(list(trace.x), list(trace.y)) for trace in ideal.data] == [([95.0], [95.0]), ([90.0], [88.0])]
    assert [(list(trace.x), list(trace.y)) for trace in difference.data] == [([0.0], [95.0]), ([-2.0], [88.0])]
    assert [trace.marker.color for trace in ideal.data] == ['blue', 'red']
    assert [trace.marker.color for trace in difference.data] == ['blue', 'red']
    assert color_lookup.call_count == 2


@pytest.mark.parametrize('inaccurate_values', [
    [None, True, False, True],
    pd.array([pd.NA, True, False, True], dtype='boolean'),
])
def test_missing_accuracy_flags_are_excluded_without_losing_valid_laps(inaccurate_values):
    laps = _laps()
    laps['IsAccurate'] = inaccurate_values
    figures = _figures(laps)
    assert [trace['name'] for trace in figures[0]['data']] == ['BBB', 'AAA']
    assert figures[0]['data'][1]['x'] == [90.0]
    assert figures[0]['data'][1]['y'] == [90.0]


@pytest.mark.parametrize('bad_time', [pd.NaT, pd.to_timedelta(0, unit='s'), pd.to_timedelta(-1, unit='s')])
def test_invalid_measured_lap_time_does_not_create_a_point(bad_time):
    laps = _laps()
    laps.loc[laps.DriverNumber == '1', 'LapTime'] = bad_time
    figures = _figures(laps)
    assert [trace['name'] for trace in figures[0]['data']] == ['BBB']
    assert [trace['name'] for trace in figures[1]['data']] == ['BBB']
