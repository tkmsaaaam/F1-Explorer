from types import SimpleNamespace

import pandas
from fastf1.exceptions import DataNotLoadedError

from f1_explorer.session_quality import collect_quality


def test_collects_deletion_correction_telemetry_and_weather_details():
    laps = pandas.DataFrame({
        "Driver": ["AAA", "BBB", "AAA"],
        "DriverNumber": ["1", "2", "1"],
        "LapNumber": [1, 2, 3],
        "Deleted": [False, True, False],
        "FastF1Generated": [False, False, True],
        "IsAccurate": [True, True, True],
    })
    summary, details = collect_quality(SimpleNamespace(
        laps=laps, car_data={"1": [1], "2": []}, pos_data={"1": [1]},
        drivers=["1", "2"], weather_data=pandas.DataFrame({"Time": [1, 2, None]}),
        race_control_messages=pandas.DataFrame({"Message": ["DELETED"]}),
    ))
    assert summary == {"削除ラップ": "1 周", "テレメトリ": "1 台",
                       "位置情報": "1 台", "天候": "観測 2 件"}
    assert details["削除ラップ"] == ["BBB 2周目"]
    assert details["補正"] == ["AAA 3周目（FastF1生成）"]
    assert details["欠測"] == ["テレメトリ 車番2", "位置情報 車番2"]


def test_unknown_and_empty_inputs_are_reported():
    summary, details = collect_quality(SimpleNamespace(
        laps=pandas.DataFrame({"LapNumber": [1]}),
        car_data={}, pos_data={}, weather_data=pandas.DataFrame(),
    ))
    assert summary["削除ラップ"] == "判定不可"
    assert summary["天候"] == "観測時刻なし"
    assert summary["位置情報"] == "取得なし"
    assert "削除ラップ判定" in details["欠測"]
    assert "天候" in details["欠測"]


def test_unloaded_attributes_do_not_raise():
    class Unloaded:
        @property
        def laps(self):
            raise DataNotLoadedError

    summary, details = collect_quality(Unloaded())
    assert summary["削除ラップ"] == "判定不可"
    assert summary["テレメトリ"] == "取得不可"
    assert details["欠測"]


def test_partial_flags_and_unknown_accuracy_are_not_measured_zero():
    session = SimpleNamespace(
        laps=pandas.DataFrame({"DriverNumber": ["4", "4"], "LapNumber": [3, 4],
                               "LapTime": [None, 80], "Deleted": [True, pandas.NA],
                               "IsAccurate": [False, pandas.NA]}),
        race_control_messages=pandas.DataFrame({"Message": ["DELETED"]}),
    )
    summary, details = collect_quality(session)
    assert summary["削除ラップ"] == "1 周（未判定 1 周）"
    assert "車番4 4周目（削除判定）" in details["欠測"]
    assert "車番4 3周目（ラップタイム）" in details["欠測"]
    assert details["精度不十分"] == ["車番4 3周目"]
    assert not details["補正"]
    session.laps["Deleted"] = False
    assert collect_quality(session)[0]["削除ラップ"] == "0 周"
    session.race_control_messages = None
    assert collect_quality(session)[0]["削除ラップ"] == "判定不可"


def test_blank_messages_and_invalid_identifiers_do_not_create_measurements():
    session = SimpleNamespace(
        laps=pandas.DataFrame({"DriverNumber": [4.0], "LapNumber": [2.5],
                               "Deleted": [False], "IsAccurate": [False]}),
        race_control_messages=pandas.DataFrame({"Message": [None, "  "]}),
        drivers=[4.0, pandas.NA], car_data={"4": [1], None: [1]}, pos_data={4: [1]},
        weather_data=pandas.DataFrame({"Time": [1]}),
    )
    summary, details = collect_quality(session)
    assert summary["削除ラップ"] == "判定不可"
    assert summary["テレメトリ"] == "1 台"
    assert details["欠測"] == ["レースコントロールメッセージ"]
    assert details["精度不十分"] == ["車番4 周回不明"]
    session.race_control_messages = pandas.DataFrame({"Message": ["GREEN FLAG"]})
    assert collect_quality(session)[0]["削除ラップ"] == "0 周"
