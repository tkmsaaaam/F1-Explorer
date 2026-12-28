from types import SimpleNamespace

import pandas as pd

from f1_explorer.visualizations.omissions import figure_omissions


def test_weather_omissions_explain_missing_weather():
    session = SimpleNamespace(name="Race", weather_data=None)
    omissions = figure_omissions(session, [])
    assert any("天候データがない" in omission for omission in omissions)
    assert omissions[0].startswith("R-01")


def test_present_items_are_not_reported():
    session = SimpleNamespace(name="Race", weather_data=[])
    omissions = figure_omissions(session, [SimpleNamespace(spec_key="position")])
    assert not any("順位推移" in omission for omission in omissions)


def test_unknown_session_has_no_omissions():
    assert figure_omissions(SimpleNamespace(name="Unknown"), []) == []


def test_weather_reasons_use_only_timed_rows_and_preserve_reserved_slots():
    weather = pd.DataFrame({"Time": [None, 1], "AirTemp": [20, None], "Rainfall": [False, True]})
    for session, code in [("Practice 2", "P-28"), ("Sprint Qualifying", "Q-23")]:
        missing = figure_omissions(SimpleNamespace(name=session, weather_data=weather), [], "距離なし")
        assert any(line.startswith(code) and "AirTemp がすべて欠測" in line for line in missing)
        assert not any("Rainfall がすべて欠測" in line for line in missing)
        assert any("WindSpeed 列がない" in line for line in missing)
        assert sum("距離なし" in line for line in missing) == 8
        assert not any(line.startswith(("P-14", "P-15", "P-16", "P-18")) for line in missing)


def test_race_missing_times_only_explain_the_time_charts():
    session = SimpleNamespace(name="Sprint", laps=pd.DataFrame({"LapTime": [None]}))
    reasons = figure_omissions(session, [])
    assert [line[:4] for line in reasons if "有効なラップタイムがない" in line] == ["R-02", "R-07", "R-18", "R-20"]
    assert any(line.startswith("R-19") and "有効な通過時刻がない" in line for line in reasons)
    assert any(line.startswith("R-21") and "比較可能な2台のピットストップがない" in line for line in reasons)


def test_pair_gap_omission_uses_crossing_times_not_lap_times():
    session = SimpleNamespace(name="Race", laps=pd.DataFrame({
        "LapTime": [None, None],
        "Time": [pd.Timedelta(seconds=100), pd.Timedelta(seconds=102)],
    }))
    reasons = figure_omissions(session, [])
    assert not any(line.startswith("R-19") and "有効な通過時刻がない" in line for line in reasons)
    assert not any(line.startswith("R-19") and "有効なラップタイムがない" in line for line in reasons)
    untimed = SimpleNamespace(name="Race", laps=pd.DataFrame({"LapTime": [90.0], "Time": [None]}))
    assert any(line.startswith("R-19") and "有効な通過時刻がない" in line
               for line in figure_omissions(untimed, []))
    single_driver = SimpleNamespace(name="Race", laps=pd.DataFrame({
        "DriverNumber": ["1", "2"],
        "Time": [pd.Timedelta(seconds=100), None],
    }))
    assert any(line.startswith("R-19") and "有効な通過時刻がない" in line
               for line in figure_omissions(single_driver, []))


def test_untimed_laps_explain_both_run_history_omissions():
    for name, expected in (("Practice 1", ["05", "06", "32"]), ("Qualifying", ["05", "06"])):
        session = SimpleNamespace(name=name, laps=pd.DataFrame({"LapTime": [pd.NaT]}))
        missing = figure_omissions(session, [])
        assert [line[2:4] for line in missing if "有効なラップタイムがない" in line] == expected


def test_weather_observations_without_utc_origin_explain_missing_chart():
    session = SimpleNamespace(name="Race", weather_data=pd.DataFrame({"Time": [pd.Timedelta(0)], "AirTemp": [20]}))
    assert any(line.startswith("R-14") and "UTC" in line for line in figure_omissions(session, []))


def test_qualifying_without_attack_card_explains_it():
    missing = figure_omissions(SimpleNamespace(name="Qualifying"), [])
    assert any(line.startswith("Q-27") and "予選区分を取得できない、または区分別のアタック周がない" in line for line in missing)
