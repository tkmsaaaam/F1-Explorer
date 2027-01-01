"""Session failures must reach the CLI and the batch runner without live data."""

import datetime
import importlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastf1.core import Laps
import matplotlib.pyplot as plt
import pandas as pd
import pytest

from f1_explorer import session_pipeline
from f1_explorer.config import Config
from f1_explorer.visualizations.report import current_report
from f1_explorer.visualizations import report as report_module
from f1_explorer.visualizations import run_volume
from f1_explorer.analysis_state import Fingerprint, manifest_path, session_is_finished
from f1_explorer.circuit import circuit_info_or_none
from f1_explorer.visualizations import weekend
from f1_explorer.visualizations.output import session_report_dir


SESSIONS = [
    ("practice", "FP1", "Practice 1"),
    ("practice", "FP2", "Practice 2"),
    ("practice", "FP3", "Practice 3"),
    ("qualifying", "Q", "Qualifying"),
    ("qualifying", "SQ", "Sprint Qualifying"),
    ("race", "R", "Race"),
    ("race", "S", "Sprint"),
]


@pytest.fixture(params=SESSIONS, ids=[code for _, code, _ in SESSIONS])
def analysis(request, monkeypatch, tmp_path):
    category, code, name = request.param
    module = importlib.import_module(f"analyze_{category}")
    config = Config(2026, 1, code, {}, [], [])
    event = MagicMock(year=2026, RoundNumber=1, EventName="Test GP", Location="Test")
    event.__getitem__.side_effect = lambda key: getattr(event, key)
    session = MagicMock(name="session")
    session.date = pd.Timestamp("2000-01-01")
    session.name = name
    session.event = event
    session.laps.pick_fastest.return_value = None
    monkeypatch.setattr(module.config_module, "load_config", MagicMock(return_value=config))
    monkeypatch.setattr(module.config_module, "fast_f1", MagicMock())
    log = MagicMock()
    monkeypatch.setattr(module.config_module, "log", lambda: log)
    monkeypatch.setattr(module.fastf1, "get_session", MagicMock(return_value=session))
    monkeypatch.setattr(session_pipeline, "session_output_dir", lambda session: tmp_path / "images")
    monkeypatch.setattr(session_pipeline, "session_report_dir", lambda session: tmp_path / "report")
    monkeypatch.setattr(session_pipeline, "build_fingerprint", MagicMock())
    monkeypatch.setattr(session_pipeline, "session_input_fingerprint", MagicMock(return_value={"algorithm": "test", "hash": "x"}))
    monkeypatch.setattr(session_pipeline.weekend, "collect_tyre_snapshot", MagicMock(
        return_value=weekend.TyreSnapshot(None, "stable-weekend-snapshot")))
    monkeypatch.setattr(session_pipeline, "session_is_finished", MagicMock(return_value=True))
    monkeypatch.setattr(session_pipeline, "should_skip", MagicMock(return_value=False))
    manifest = MagicMock()
    monkeypatch.setattr(session_pipeline, "write_success_manifest", manifest)
    report_dir = tmp_path / "report"
    manifest_path(report_dir).parent.mkdir(parents=True, exist_ok=True)
    manifest_path(report_dir).write_text('{"previous":"success"}', encoding="utf-8")
    report = report_module.SessionReport(session, tmp_path / "images", report_dir=report_dir)
    for method in ("write", "register_plotly", "written_output_paths", "required_png_paths"):
        monkeypatch.setattr(report, method, MagicMock())
    monkeypatch.setattr(session_pipeline, "SessionReport", MagicMock(return_value=report))
    for function in ("plot_lap_number_by_timing", "plot_laptime", "plot_laptime_by_timing",
                     "plot_laptime_by_lap_number", "plot_pit_time"):
        monkeypatch.setattr(module.run_volume, function, MagicMock())
    monkeypatch.setattr(module.weather, "execute", MagicMock())
    if category == "race":
        monkeypatch.setattr(module.race, "execute", MagicMock())
    else:
        monkeypatch.setattr(session_pipeline, "resolve_separators", MagicMock(return_value=SimpleNamespace(
            separators=[], boundaries=[], pending_save=False, source="saved")))
        monkeypatch.setattr(session_pipeline, "persist_resolution", MagicMock(return_value=False))
        monkeypatch.setattr(module.segment_analysis, "circuit_info_or_none", MagicMock(return_value=None))
        monkeypatch.setattr(module, "save_plotly", MagicMock())
        for function in ("plot_flat_out", "plot_ideal_best_pair",
                         "plot_speed_and_laptime", "plot_tyre_age_and_laptime"):
            monkeypatch.setattr(module.short_runs, function, MagicMock())
        if category == "practice":
            monkeypatch.setattr(module.long_runs, "plot_by_tyre_age_and_tyre", MagicMock())
            functions = ("make_practice_best", "make_practice_speed", "make_telemetry_comparison",
                         "make_track_map_comparison")
        else:
            functions = ("make_qualifying_best", "make_qualifying_speed",
                         "make_qualifying_telemetry", "make_qualifying_track_map")
        for function in functions:
            monkeypatch.setattr(module, function, MagicMock())
    return SimpleNamespace(module=module, category=category, config=config, session=session,
                           report=report, manifest=manifest, log=log, report_dir=report_dir)


def test_setup_failure_returns_nonzero_without_success_record(analysis):
    analysis.module.config_module.load_config.side_effect = ValueError("invalid config")
    assert analysis.module.main() == 1
    analysis.module.fastf1.get_session.assert_not_called()
    analysis.manifest.assert_not_called()
    analysis.log.warning.assert_called_once()


def test_wrong_category_returns_nonzero(analysis):
    analysis.config.session_category = None
    assert analysis.module.main() == 1
    analysis.module.fastf1.get_session.assert_not_called()
    analysis.manifest.assert_not_called()


def test_session_lookup_failure_returns_nonzero(analysis):
    analysis.module.fastf1.get_session.side_effect = ValueError("session unavailable")
    assert analysis.module.main() == 1
    analysis.manifest.assert_not_called()


def test_unknown_session_name_is_failure(analysis):
    analysis.session.name = "Unknown"
    assert analysis.module.main() == 1
    analysis.session.load.assert_not_called()
    analysis.manifest.assert_not_called()


def test_future_session_skips_before_loading_even_with_force(analysis):
    future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
    analysis.session.date = pd.Timestamp(future).tz_convert(None)
    assert analysis.module.main(force=True) == 0
    analysis.session.load.assert_not_called()
    session_pipeline.should_skip.assert_not_called()
    session_pipeline.SessionReport.assert_not_called()
    analysis.manifest.assert_not_called()


def _scheduled_event(now, names, slot, offset, year):
    """Build a real FastF1 Event so Session.date comes from its schedule."""
    from fastf1.events import Event

    fields = dict(EventName="Test GP", EventDate=now, RoundNumber=1, F1ApiSupport=True)
    for index, name in enumerate(names, start=1):
        utc = now + datetime.timedelta(days=index - slot, hours=offset)
        fields[f"Session{index}"] = name
        fields[f"Session{index}DateUtc"] = utc
        fields[f"Session{index}Date"] = utc.tz_localize("UTC").tz_convert("Asia/Tokyo")
    return Event(fields, year=year)


@pytest.mark.parametrize("year,category,code,names,slot", [
    (2025, "practice", "FP2", ["Practice 1", "Practice 2", "Practice 3", "Qualifying", "Race"], 2),
    (2021, "practice", "FP2", ["Practice 1", "Qualifying", "Practice 2", "Sprint", "Race"], 3),
    (2022, "race", "S", ["Practice 1", "Qualifying", "Practice 2", "Sprint", "Race"], 4),
    (2023, "qualifying", "Q", ["Practice 1", "Qualifying", "Sprint Shootout", "Sprint", "Race"], 2),
    (2023, "qualifying", "SQ", ["Practice 1", "Qualifying", "Sprint Shootout", "Sprint", "Race"], 3),
    (2024, "qualifying", "SQ", ["Practice 1", "Sprint Qualifying", "Sprint", "Qualifying", "Race"], 2),
])
def test_entrypoint_loads_only_after_scheduled_start(monkeypatch, tmp_path, year, category, code, names, slot):
    """Real FastF1 objects verify that the guard uses the configured session's slot."""
    from fastf1.core import Session

    module = importlib.import_module(f"analyze_{category}")
    config = Config(year, 1, code, {}, [], [])
    monkeypatch.setattr(module.config_module, "load_config", lambda: config)
    monkeypatch.setattr(module.config_module, "fast_f1", lambda: None)
    monkeypatch.setattr(session_pipeline, "session_output_dir", lambda session: tmp_path)
    monkeypatch.setattr(session_pipeline, "session_report_dir", lambda session: tmp_path)
    monkeypatch.setattr(session_pipeline, "build_fingerprint", MagicMock())
    monkeypatch.setattr(session_pipeline, "session_input_fingerprint", MagicMock())
    monkeypatch.setattr(session_pipeline.weekend, "collect_tyre_snapshot",
                        lambda *args: weekend.TyreSnapshot(None, "stable-weekend-snapshot"))
    monkeypatch.setattr(session_pipeline, "session_is_finished", lambda session: True)
    monkeypatch.setattr(session_pipeline, "should_skip", lambda *args, **kwargs: True)
    monkeypatch.setattr(session_pipeline, "resolve_separators", MagicMock(return_value=SimpleNamespace(
        separators=[], boundaries=[], pending_save=False, source="saved")))
    loaded = []
    monkeypatch.setattr(Session, "load", lambda session, **kwargs: loaded.append(session.name))
    now = pd.Timestamp.now("UTC").tz_localize(None)
    expected_name = names[slot - 1]
    for offset in (1, -1):
        event = _scheduled_event(now, names, slot, offset, year)
        monkeypatch.setattr(module.fastf1.events, "get_event", lambda *args, **kwargs: event)
        assert module.main() == 0
        assert loaded == ([] if offset > 0 else [expected_name])


@pytest.mark.parametrize("force", [False, True], ids=["normal", "force"])
@pytest.mark.parametrize("status", ["Ends", "Started", None, "Finalised"],
                         ids=["ends", "started", "unknown", "finalised-hash-failure"])
def test_unfinished_or_unhashable_input_writes_report_without_success_manifest(analysis, force, status):
    analysis.session.session_status = pd.DataFrame({"Status": [status]})
    session_pipeline.session_is_finished.side_effect = session_is_finished
    session_pipeline.session_input_fingerprint.return_value = None
    if analysis.category != "race":
        session_pipeline.resolve_separators.return_value.pending_save = True

    assert analysis.module.main(force=force) == 0

    if status == "Finalised":
        session_pipeline.session_input_fingerprint.assert_called_once_with(
            analysis.session, include_messages=True)
    else:
        session_pipeline.session_input_fingerprint.assert_not_called()
    assert session_pipeline.build_fingerprint.call_count == 1
    if analysis.category != "race":
        session_pipeline.persist_resolution.assert_called_once_with(
            session_pipeline.resolve_separators.return_value, Path("config.json"),
            analysis.session, refresh=False)
    analysis.report.write.assert_called_once_with(scan_existing=False)
    assert not manifest_path(analysis.report_dir).exists()
    analysis.manifest.assert_not_called()


@pytest.mark.parametrize("stage", ["load", "analysis", "report", "manifest"])
def test_unhandled_failure_propagates_without_new_success_record(analysis, stage):
    failing_call = {
        "load": analysis.session.load,
        "analysis": analysis.module.run_volume.plot_laptime,
        "report": analysis.report.write,
        "manifest": analysis.manifest,
    }[stage]
    failing_call.side_effect = RuntimeError(f"{stage} failed")
    with pytest.raises(RuntimeError, match=f"{stage} failed"):
        analysis.module.main()
    if stage == "load":
        assert not manifest_path(analysis.report_dir).exists()
    if stage != "manifest":
        analysis.manifest.assert_not_called()
    assert current_report() is None


@pytest.mark.parametrize("analysis", [
    ("practice", "FP1", "Practice 1"),
    ("qualifying", "Q", "Qualifying"),
], indirect=True, ids=["FP", "Q"])
@pytest.mark.parametrize("telemetry", [
    None,
    pd.DataFrame(),
    pd.DataFrame({"Time": [0, 1]}),
    pd.DataFrame({"Distance": [float("nan")] * 3}),
    pd.DataFrame({"Distance": [float("nan"), float("inf")]}),
    pd.DataFrame({"Distance": [0, 0]}),
])
def test_missing_fastest_distance_skips_circuit_charts_and_writes_report(analysis, telemetry, monkeypatch):
    module = analysis.module
    mini_segment = MagicMock()
    segment_tables = MagicMock()
    prepare_samples = MagicMock()
    monkeypatch.setattr(module.segment_analysis, "plot_mini_segment_on_circuit", mini_segment)
    monkeypatch.setattr(module.segment_analysis, "compute_and_save_segment_tables_plotly", segment_tables)
    monkeypatch.setattr(module.segment_analysis, "prepare_segment_car_data", prepare_samples)
    fastest = MagicMock()
    analysis.session.laps.pick_fastest.return_value = fastest
    module.segment_analysis.circuit_info_or_none.return_value = SimpleNamespace(
        corners=pd.DataFrame({"Distance": [100.0]}),
    )
    monkeypatch.setattr(module.segment_analysis, "lap_telemetry_without_driver_ahead", MagicMock(return_value=telemetry))

    assert module.main() == 0

    mini_segment.assert_not_called()
    segment_tables.assert_not_called()
    prepare_samples.assert_not_called()
    comparison = (module.make_telemetry_comparison if analysis.category == "practice"
                  else module.make_qualifying_telemetry)
    comparison.assert_called_once_with(analysis.session, car_data_by_driver=None)
    module.weather.execute.assert_called_once()
    analysis.report.write.assert_called_once()
    assert analysis.report.segment_reason == "最速周の有効な終端距離がない"
    analysis.log.warning.assert_any_call("Skipping circuit-dependent analysis without valid fastest-lap distances")


@pytest.mark.parametrize("analysis", [
    ("practice", "FP1", "Practice 1"),
    ("qualifying", "Q", "Qualifying"),
], indirect=True, ids=["FP", "Q"])
@pytest.mark.parametrize("has_circuit", [True, False], ids=["with-circuit", "without-circuit"])
def test_entrypoint_prepares_shared_car_data_only_for_segment_tables(analysis, has_circuit, monkeypatch):
    module = analysis.module
    shared = {'1': MagicMock()}
    prepare = MagicMock(return_value=shared)
    tables = MagicMock()
    monkeypatch.setattr(module.segment_analysis, 'prepare_segment_car_data', prepare)
    monkeypatch.setattr(module.segment_analysis, 'compute_and_save_segment_tables_plotly', tables)
    maps = MagicMock()
    monkeypatch.setattr(module.segment_analysis, 'plot_mini_segment_on_circuit', maps)
    analysis.session.laps.pick_fastest.return_value = MagicMock()
    if has_circuit:
        module.segment_analysis.circuit_info_or_none.return_value = SimpleNamespace(
            corners=pd.DataFrame({"Distance": [100.0], "Number": [1]}),
        )
    monkeypatch.setattr(module.segment_analysis, 'lap_telemetry_without_driver_ahead', MagicMock(
        return_value=pd.DataFrame({'Distance': [0., 100., 250.]})))

    assert module.main() == 0

    telemetry = (module.make_telemetry_comparison if analysis.category == 'practice'
                 else module.make_qualifying_telemetry)
    if has_circuit:
        prepare.assert_called_once_with(analysis.session)
        assert [call.args[3] for call in maps.call_args_list] == ["corners", "mini_segments"]
        assert maps.call_args_list[0].args[2] == [0, 100, 250]
        corners, mini = tables.call_args_list
        assert Path(corners.args[1]).name == "corners"
        assert corners.args[2] == [0, 100, 250]
        assert corners.kwargs.get("color_by_corner_speed", False) is (analysis.category == "qualifying")
        assert Path(mini.args[1]).name == "mini_segments"
        assert not mini.kwargs.get("color_by_corner_speed", False)
        assert all(call.kwargs['car_data_by_driver'] is shared for call in tables.call_args_list)
        telemetry.assert_called_once_with(analysis.session, car_data_by_driver=shared)
    else:
        prepare.assert_not_called()
        maps.assert_not_called()
        tables.assert_not_called()
        telemetry.assert_called_once_with(analysis.session, car_data_by_driver=None)


@pytest.mark.parametrize("stage", ["analysis", "registration", "report"])
def test_report_context_is_restored_after_analysis_failures(analysis, monkeypatch, stage):
    category = analysis.module.__name__.removeprefix("analyze_")
    initial = MagicMock(name="previous report")
    token = report_module._CURRENT_REPORT.set(initial)
    try:
        if stage == "analysis":
            analysis.module.run_volume.plot_laptime.side_effect = RuntimeError("injected analysis failure")
        elif stage == "registration":
            analysis.report.register_plotly.side_effect = RuntimeError("injected registration failure")
            if category == "race":
                monkeypatch.setattr(analysis.module.race, "execute", lambda *args: analysis.report.register_plotly(None, "x"))
            else:
                monkeypatch.setattr(analysis.module, "save_plotly", lambda *args, **kwargs: analysis.report.register_plotly(None, "x"))
        else:
            analysis.report.write.side_effect = RuntimeError("injected report failure")
        before = set(plt.get_fignums())
        with pytest.raises(RuntimeError):
            analysis.module.main(force=True)
        assert current_report() is initial
        assert set(plt.get_fignums()) == before
        assert not manifest_path(analysis.report_dir).exists()
        analysis.manifest.assert_not_called()
    finally:
        report_module._CURRENT_REPORT.reset(token)


@pytest.mark.parametrize("stage", ["analysis", "report", "manifest"])
def test_normal_run_retries_after_failed_forced_regeneration(analysis, stage):
    manifest = manifest_path(analysis.report_dir)
    assert manifest.is_file()
    if stage == "analysis":
        analysis.module.run_volume.plot_laptime.side_effect = [RuntimeError("figure failed"), None]
    elif stage == "report":
        analysis.report.write.side_effect = [RuntimeError("HTML failed"), None]
    else:
        analysis.manifest.side_effect = [RuntimeError("manifest failed"), None]
    with pytest.raises(RuntimeError):
        analysis.module.main(force=True)
    assert not manifest.exists()
    assert analysis.manifest.call_count == (1 if stage == "manifest" else 0)

    assert analysis.module.main(force=False) == 0
    assert analysis.report.write.call_count == (1 if stage == "analysis" else 2)
    assert analysis.manifest.call_count == (2 if stage == "manifest" else 1)


def test_figure_construction_failure_closes_only_owned_figure(monkeypatch, tmp_path):
    laps = pd.DataFrame({
        "Stint": [1], "DriverNumber": ["1"], "Team": ["Ferrari"], "LapNumber": [1],
        "LapStartDate": [datetime.datetime(2026, 1, 1)], "Driver": ["Driver"],
    })
    session = MagicMock()
    session.laps = laps
    session.event.year = 2026
    unrelated = plt.figure()
    before = set(plt.get_fignums())
    monkeypatch.setattr(run_volume, "driver_linestyle", lambda *args: "solid")
    monkeypatch.setattr("fastf1.plotting.get_team_color", lambda *args: "red")
    monkeypatch.setattr(run_volume, "save_matplotlib", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError, match="plot failed"):
        with monkeypatch.context() as patcher:
            patcher.setattr(run_volume.plt.Axes, "plot", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("plot failed")))
            run_volume.plot_lap_number_by_timing(session, MagicMock(), output_dir=tmp_path)
    assert set(plt.get_fignums()) == before
    assert unrelated.number in plt.get_fignums()
    plt.close(unrelated)


@pytest.mark.parametrize("future", [False, True], ids=["setup-error", "future-skip"])
def test_cli_exits_with_main_status(analysis, monkeypatch, future):
    if future:
        analysis.session.date = pd.Timestamp.now("UTC").tz_localize(None) + datetime.timedelta(days=1)
    else:
        analysis.module.config_module.load_config.side_effect = ValueError("invalid config")
    monkeypatch.setattr("sys.argv", [analysis.module.__file__])
    with pytest.raises(SystemExit) as error:
        runpy.run_path(analysis.module.__file__, run_name="__main__")
    assert error.value.code == (0 if future else 1)
    analysis.session.load.assert_not_called()


@pytest.mark.parametrize("category", ["practice", "qualifying", "race"])
def test_process_with_missing_config_exits_one(category, tmp_path):
    script = Path(__file__).resolve().parents[1] / f"analyze_{category}.py"
    result = subprocess.run(
        [sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True,
        check=False, timeout=60,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "setup is failed" in result.stdout + result.stderr
    assert list(tmp_path.iterdir()) == []


def test_load_options_and_manifest_outputs_keep_session_contract(analysis):
    png = analysis.report.output_dir / "current.png"
    analysis.report.written_output_paths.return_value = (png,)
    analysis.report.required_png_paths.return_value = (png,)
    assert analysis.module.main() == 0
    analysis.report.write.assert_called_once_with(scan_existing=False)
    analysis.manifest.assert_called_once()
    is_race = analysis.category == "race"
    analysis.session.load.assert_called_once_with()
    session_pipeline.session_input_fingerprint.assert_called_once_with(
        analysis.session, include_messages=True)
    assert session_pipeline.build_fingerprint.call_count == 1
    args, kwargs = analysis.manifest.call_args
    assert args[2] == {
        "year": 2026, "round": 1, "session": analysis.session.name,
        "entrypoint": Path(analysis.module.__file__).name,
    }
    logs = ()
    if is_race:
        logs = tuple(analysis.report.output_dir / name
                     for name in ("timestamp.txt", "race_control.txt", "track_status.txt"))
    assert kwargs["extra_output_paths"] == (png, *logs)
    assert kwargs["required_output_paths"] == (analysis.report.report_dir / "report.html", png, *logs)
    assert kwargs["session_input"] == {
        "algorithm": "test", "hash": "x", "weekend_tyres": "stable-weekend-snapshot", "tyre_corrections": []}


@pytest.mark.parametrize("force", [False, True])
def test_reuse_is_checked_after_loading_and_force_is_forwarded(analysis, force):
    def check(*args, **kwargs):
        analysis.session.load.assert_called_once()
        assert kwargs["force"] is force
        assert kwargs["complete"] is True
        assert kwargs["session_input"] == {
            "algorithm": "test", "hash": "x", "weekend_tyres": "stable-weekend-snapshot", "tyre_corrections": []}
        return not force

    session_pipeline.should_skip.side_effect = check
    assert analysis.module.main(force=force) == 0
    session_pipeline.should_skip.assert_called_once()
    assert manifest_path(analysis.report_dir).exists() is (not force)
    if force:
        analysis.report.write.assert_called_once_with(scan_existing=False)
    else:
        session_pipeline.SessionReport.assert_not_called()
        analysis.manifest.assert_not_called()


def test_practice_reuse_tracks_later_qualifying_tyre_input(monkeypatch, tmp_path):
    module = importlib.import_module("analyze_practice")
    config = Config(2026, 13, "FP1", {}, [], [])
    now = pd.Timestamp.now("UTC").tz_localize(None)
    schedule = {"Session1": "Practice 1", "Session4": "Qualifying"}
    event = SimpleNamespace(year=2026, RoundNumber=13, EventName="Test GP", Location="Test",
                            EventFormat="conventional", get=schedule.get)

    def timed_session(name, date, compound):
        return SimpleNamespace(
            name=name, date=date, event=event, drivers=["1"],
            results=pd.DataFrame({"Abbreviation": ["AAA"]}),
            laps=Laps({"Driver": ["AAA"], "DriverNumber": ["1"], "FreshTyre": [True],
                       "Stint": [1], "Compound": [compound]}),
            session_status=pd.DataFrame({"Status": ["Finished"]}),
            get_driver=lambda _: SimpleNamespace(Abbreviation="AAA"), load=MagicMock(),
        )

    fp1 = timed_session("Practice 1", now - datetime.timedelta(days=2), "SOFT")
    q = timed_session("Qualifying", now + datetime.timedelta(days=1), "HARD")
    event.get_session = {1: fp1, 4: q}.__getitem__
    sessions = {"FP1": fp1, "Q": q}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module.config_module, "load_config", lambda: config)
    monkeypatch.setattr(module.config_module, "fast_f1", lambda: None)
    monkeypatch.setattr(module.config_module, "log", lambda: MagicMock())
    monkeypatch.setattr(report_module, "_plotly_js", lambda: "")
    fingerprint = Fingerprint({}, "source", "python", {}, "environment", None, None)
    monkeypatch.setattr(session_pipeline, "build_fingerprint", lambda *args: fingerprint)
    monkeypatch.setattr(session_pipeline, "session_input_fingerprint", lambda *args, **kwargs: {
        "algorithm": "test", "hash": "same-fp1"})
    monkeypatch.setattr(session_pipeline, "resolve_separators", lambda *args, **kwargs:
                        SimpleNamespace(separators=[], boundaries=[], pending_save=False, source="saved"))
    monkeypatch.setattr(session_pipeline, "persist_resolution", MagicMock(return_value=False))

    def get_weekend_session(year, rnd, code):
        try:
            return sessions[code]
        except KeyError as error:
            raise ValueError("session unavailable") from error

    monkeypatch.setattr(module.fastf1, "get_session", get_weekend_session)

    def write_required_output(*args):
        report = current_report()
        png, = report.required_png_paths()
        png.parent.mkdir(parents=True, exist_ok=True)
        png.touch()
        report.record_written_output(png)
        return ()

    figures = MagicMock(side_effect=write_required_output)
    monkeypatch.setattr(module, "_figures", figures)
    report_dir = session_report_dir(fp1)
    manifest = manifest_path(report_dir)

    def read_tyre_cells():
        html = (report_dir / "report.html").read_text(encoding="utf-8")
        assert '[P-27]' in html
        payload = re.search(r'<script type="application/json" id="figure-data-[^"]*tyres[^"]*">(.*?)</script>', html, re.S)
        assert payload is not None
        table, = json.loads(payload[1])["data"]
        assert table["header"]["values"] == ["AAA"]
        return table["cells"]["values"][0]

    assert module.main() == 0
    q.load.assert_not_called()
    assert read_tyre_cells() == ["0(2)", "0(3)", "1(8)", "0(5)", "0(2)", "FP1"]
    assert manifest.is_file()

    q.date = now - datetime.timedelta(days=1)
    assert module.main() == 0
    assert read_tyre_cells() == ["1(2)", "0(3)", "1(8)", "0(5)", "0(2)", "FP1", "Q"]
    assert manifest.is_file()

    assert module.main() == 0
    assert figures.call_count == 2
    assert q.load.call_count == 2

    q.load.side_effect = RuntimeError("qualifying data unavailable")
    assert module.main() == 0
    assert read_tyre_cells() == ["0(2)", "0(3)", "1(8)", "0(5)", "0(2)", "FP1"]
    assert not manifest.exists()


@pytest.mark.parametrize("analysis", SESSIONS[:5], indirect=True)
@pytest.mark.parametrize("mode", ["force", "refresh", "pending", "save-skipped", "save-failure"])
def test_separator_resolution_persistence_and_post_save_fingerprint(analysis, mode):
    resolution = session_pipeline.resolve_separators.return_value
    resolution.pending_save = mode in {"pending", "save-skipped", "save-failure"}
    session_pipeline.persist_resolution.return_value = mode == "pending"
    before, after = object(), object()
    session_pipeline.build_fingerprint.side_effect = [before, after]
    if resolution.pending_save:
        session_pipeline.should_skip.return_value = True
    if mode == "save-failure":
        session_pipeline.persist_resolution.side_effect = OSError("read only")
    assert analysis.module.main(force=mode == "force", refresh_separators=mode == "refresh") == 0
    assert session_pipeline.resolve_separators.call_args.kwargs["refresh"] is (mode == "refresh")
    session_pipeline.persist_resolution.assert_called_once_with(
        resolution, Path("config.json"), analysis.session, refresh=mode == "refresh")
    if resolution.pending_save:
        session_pipeline.should_skip.assert_not_called()
    else:
        assert session_pipeline.should_skip.call_args.kwargs["force"] is (mode in {"force", "refresh"})
    if mode in {"save-failure", "save-skipped"}:
        analysis.manifest.assert_not_called()
        assert not manifest_path(analysis.report_dir).exists()
    else:
        assert analysis.manifest.call_args.args[1] is (after if mode == "pending" else before)
    assert session_pipeline.build_fingerprint.call_count == (2 if mode == "pending" else 1)
    analysis.report.write.assert_called_once_with(scan_existing=False)
    if mode == "save-failure":
        analysis.log.warning.assert_any_call("automatic separators were not saved", error="read only")


def test_cli_options_remain_category_specific(analysis):
    assert analysis.module.parse_args([]).force is False
    assert analysis.module.parse_args(["--force"]).force is True
    if analysis.category == "race":
        with pytest.raises(SystemExit) as error:
            analysis.module.parse_args(["--refresh-separators"])
        assert error.value.code == 2
    else:
        assert analysis.module.parse_args([]).refresh_separators is False
        assert analysis.module.parse_args(["--refresh-separators"]).refresh_separators is True


@pytest.mark.parametrize("analysis", [SESSIONS[0]], indirect=True)
@pytest.mark.parametrize("source,refresh,expected", [
    ("configured_fallback", False, "旧形式の距離配列"),
    ("fallback_corners", False, "コーナー設定"),
    ("saved_auto", True, "この開催の保存値"),
    ("saved_auto", False, None),
])
def test_report_explains_separator_fallback(analysis, source, refresh, expected):
    session_pipeline.resolve_separators.return_value.source = source
    analysis.report.write = report_module.SessionReport.write.__get__(analysis.report)
    assert analysis.module.main(refresh_separators=refresh) == 0
    html = (analysis.report_dir / "report.html").read_text()
    if expected is None:
        assert "推定できなかったため" not in html
    else:
        assert expected in html.split("</header>")[0]


def test_session_report_quality_uses_loaded_session_and_escapes_details(analysis, monkeypatch):
    import logging

    logger = logging.getLogger("fastf1.fastf1.core")
    analysis.session.load.side_effect = lambda: logger.warning("Fixed incorrect tyre stint information for driver '81'")
    analysis.session.session_status = pd.DataFrame({"Status": ["Started", "Finished", "Finalised", "Ends"]})
    analysis.session.laps = pd.DataFrame({"Driver": ["<PIA>"], "LapNumber": [8], "Deleted": [True]})
    analysis.session.race_control_messages = pd.DataFrame({"Message": ["DELETED"]})
    analysis.report.write = report_module.SessionReport.write.__get__(analysis.report)
    if analysis.category != "race":
        session_pipeline.resolve_separators.return_value.source = "estimated"
    monkeypatch.setattr(analysis.module, "_figures", MagicMock(return_value=()))
    assert analysis.module.main() == 0
    html = (analysis.report_dir / "report.html").read_text()
    panel = html.split("<nav>")[0]
    assert "データ品質" in panel and ">確定（Ends）" in panel
    assert "読込完了" in panel and "Generated:" in panel
    assert all(name in panel for name in ("Python ", "FastF1 ", "pandas "))
    assert "FastF1 の LapNumber" in panel
    assert "車番 81" in panel and "&lt;PIA&gt; 8周目" in panel
    assert "<PIA>" not in panel
    assert ("対象外" if analysis.category == "race" else "今回の自動推定") in panel
    assert session_pipeline.should_skip.call_args.kwargs["session_input"]["tyre_corrections"] == analysis.report.corrections


@pytest.mark.parametrize("analysis", [SESSIONS[-1]], indirect=True)
def test_unavailable_tyre_warnings_are_recorded_in_report_and_reuse_inputs(analysis, caplog):
    import logging

    analysis.report.write = report_module.SessionReport.write.__get__(analysis.report)
    with caplog.at_level(logging.ERROR, logger="fastf1.fastf1.core"):
        assert analysis.module.main() == 0
    assert "警告ログが無効" in (analysis.report_dir / "report.html").read_text()
    assert session_pipeline.should_skip.call_args.kwargs["session_input"]["tyre_corrections"] is None


@pytest.mark.parametrize("failure", [{"side_effect": ConnectionError("offline")}, {"return_value": None}],
                         ids=["exception", "no-data"])
def test_report_without_circuit_info_is_not_reusable(analysis, failure):
    def draw(*args, **kwargs):
        circuit_info_or_none(analysis.session, analysis.log)

    analysis.module.run_volume.plot_laptime.side_effect = draw
    analysis.session.get_circuit_info.configure_mock(**failure)
    assert analysis.module.main() == 0
    analysis.report.write.assert_called_once_with(scan_existing=False)
    assert not manifest_path(analysis.report_dir).exists()
    analysis.manifest.assert_not_called()

    analysis.session.get_circuit_info.configure_mock(side_effect=None, return_value=SimpleNamespace())
    assert analysis.module.main() == 0
    analysis.manifest.assert_called_once()
