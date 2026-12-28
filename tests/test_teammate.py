import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas
import pytest
from fastf1.exceptions import DataNotLoadedError

import analyze_season
from f1_explorer.visualizations.race_pace import PaceLap
from f1_explorer.visualizations.teammate import (
    collect_session, compare_pace, compare_teammates, race_outcome, summarize,
)
from f1_explorer.visualizations.teammate_report import build_gap_figure, render_teammate_section


def _row(driver, number, team="Alpha", team_id="alpha", q=(None, None, None), **race):
    row = {"Abbreviation": driver, "DriverNumber": str(number), "TeamName": team, "TeamId": team_id,
           "TeamColor": "112233"}
    for name, seconds in zip(("Q1", "Q2", "Q3"), q):
        row[name] = pandas.NaT if seconds is None else pandas.Timedelta(seconds=seconds)
    row.update(race)
    return row


def _race_row(driver, number, position, *, status="Finished", classified=None, points=0.0, **kwargs):
    return _row(driver, number, Status=status, Position=position, Points=points,
                ClassifiedPosition=str(position) if classified is None else classified, **kwargs)


def _session(code, *rows, round_number=1, event="Example GP", laps=None, **kwargs):
    return collect_session(round_number, event, code, pandas.DataFrame(list(rows)), laps, **kwargs)


def _only_item(*sessions, **kwargs):
    pairs = compare_teammates(sessions, **kwargs)
    assert len(pairs) == 1
    assert len(pairs[0].sessions) == len(sessions)
    return pairs[0].sessions[-1]


@pytest.mark.parametrize("times_a, times_b, segment, winner, gap", [
    ((90, 89, 80), (91, 88, 80.8), "Q3", "a", 0.8),
    ((90, 80, 79), (91, 79.2, None), "Q2", "b", -0.8),
    ((80, None, None), (80.4, 79, 78), "Q1", "a", 0.4),
    ((90, 85, 80), (90, 85, 80), "Q3", "tie", 0.0),
])
def test_qualifying_uses_last_common_segment(times_a, times_b, segment, winner, gap):
    session = _session("Q", _row("AAA", 1, q=times_a), _row("BBB", 2, q=times_b))
    item = _only_item(session)
    index = int(segment[1]) - 1
    assert (item.reason, item.segment, item.winner) == (None, segment, winner)
    assert item.gap_seconds == pytest.approx(gap)
    assert item.gap_percent == pytest.approx(gap / times_a[index] * 100)


@pytest.mark.parametrize("times_a, times_b, reason", [
    ((90, None, None), (None, None, None), "no_common_segment"),
    ((90, None, None), (None, 89, None), "no_common_segment"),
    ((0, None, None), (90, None, None), "no_common_segment"),
    ((None, None, None), (None, None, None), "session_times_missing"),
])
def test_qualifying_missing_times_are_not_zero(times_a, times_b, reason):
    item = _only_item(_session("Q", _row("AAA", 1, q=times_a), _row("BBB", 2, q=times_b)))
    assert (item.reason, item.winner, item.gap_seconds, item.gap_percent) == (reason, None, None, None)


@pytest.mark.parametrize("status, classified, expected", [
    ("Finished", "1", "finished"),
    ("Lapped", "12", "finished"),
    ("+1 Lap", "9", "finished"),
    ("Retired", "17", "retired"),
    ("Retired", "R", "retired"),
    ("Lapped", "R", "not_classified"),
    ("Retired", "W", "did_not_start"),
    ("Did not start", "R", "did_not_start"),
    ("Finished", "D", "disqualified"),
    ("Retired", "E", "disqualified"),
    ("Withdrew", "17", "retired"),
    ("Withdrew", "R", "did_not_start"),
    ("Disqualified", "17", "disqualified"),
    ("Not classified", "R", "not_classified"),
    ("Retired", "N", "not_classified"),
    (None, None, "unknown"),
])
def test_race_outcome(status, classified, expected):
    assert race_outcome(status, classified) == expected


@pytest.mark.parametrize("status, classified, reason", [
    ("Finished", "2", None),
    ("+1 Lap", "2", None),
    ("Retired", "2", "retired"),
    ("Lapped", "R", "not_classified"),
    ("Did not start", "W", "did_not_start"),
    ("Disqualified", "D", "disqualified"),
])
def test_race_win_needs_both_at_flag_but_points_still_count(status, classified, reason):
    session = _session("R", _race_row("AAA", 1, 1, points=25),
                       _race_row("BBB", 2, 2, status=status, classified=classified, points=18))
    pair = compare_teammates([session])[0]
    total = summarize(pair, "R")
    assert pair.sessions[0].reason == reason
    assert (total.wins_a, total.wins_b, total.compared) == ((1, 0, 1) if reason is None else (0, 0, 0))
    assert (total.points_a, total.points_b, total.points_sessions) == (25, 18, 1)
    assert total.reasons == (() if reason is None else ((reason, 1),))
    assert summarize(pair, "Q") is None


def test_missing_points_are_not_counted_as_zero():
    session = _session("S", _race_row("AAA", 1, 1, points=8), _race_row("BBB", 2, 2, points=float("nan")))
    total = summarize(compare_teammates([session])[0], "S")
    assert (total.points_a, total.points_b, total.points_sessions) == (None, None, 0)


def _pace(numbers, lap_time, *, compound="SOFT", tyre_life=5.0, reasons=()):
    return [PaceLap(1, "X", number, lap_time, 1, compound, tyre_life, reasons) for number in numbers]


@pytest.mark.parametrize("other, matched", [
    (_pace(range(2, 7), 91.0), 5),
    (_pace(range(2, 7), 91.0, tyre_life=8.0), 5),
    (_pace(range(2, 7), 91.0, tyre_life=8.5), 0),
    (_pace(range(2, 7), 91.0, compound="MEDIUM"), 0),
    (_pace(range(2, 7), 91.0, compound="UNKNOWN"), 0),
    (_pace(range(2, 7), 91.0, reasons=("pit",)), 0),
    (_pace(range(12, 17), 91.0), 0),
    (_pace(range(2, 6), 91.0), 4),
])
def test_pace_matching_conditions(other, matched):
    result = compare_pace(_pace(range(2, 7), 90.0), other)
    assert len(result.laps) == matched
    if matched >= 5:
        assert result.reason is None
        assert result.median_seconds == pytest.approx(1.0)
        assert result.median_percent == pytest.approx(100 / 90)
    else:
        assert result.reason is not None
        assert (result.median_seconds, result.median_percent) == (None, None)


def test_pace_takes_medians_of_per_lap_differences():
    own = [PaceLap(1, "A", n, t, 1, "HARD", 3.0, ()) for n, t in zip(range(2, 7), (100, 90, 95, 80, 110))]
    other = [PaceLap(2, "B", n, t, 1, "HARD", 3.0, ()) for n, t in zip(range(2, 7), (101, 92, 94, 80.5, 120))]
    result = compare_pace(own, other)
    assert result.median_seconds == pytest.approx(1.0)
    assert result.median_percent == pytest.approx(1.0)


def test_race_pace_from_lap_frame_survives_retirement():
    rows = [{"DriverNumber": str(number), "Driver": name, "LapNumber": lap,
             "LapTime": pandas.Timedelta(seconds=seconds), "Compound": "SOFT", "TyreLife": lap,
             "PitInTime": pandas.NaT, "PitOutTime": pandas.NaT, "IsAccurate": True, "Deleted": False,
             "TrackStatus": "4" if lap == 8 else "1", "Stint": 1}
            for number, name, seconds in ((1, "AAA", 90), (2, "BBB", 90.5)) for lap in range(1, 9)]
    session = _session("R", _race_row("AAA", 1, 1), _race_row("BBB", 2, 20, status="Retired", classified="R"),
                       laps=pandas.DataFrame(rows))
    item = _only_item(session)
    assert item.reason == "retired"
    assert item.pace.laps == (2, 3, 4, 5, 6, 7)
    assert item.pace.median_seconds == pytest.approx(0.5)


def test_substitution_and_team_move_make_separate_pairs_in_rank_order():
    ranks = {"BBB": 0, "AAA": 1, "CCC": 2, "DDD": 3}
    times = (90, None, None)
    first = _session("Q", _row("AAA", 1, q=times), _row("BBB", 2, q=(91, None, None)),
                     _row("CCC", 3, "Beta", "beta", q=times), _row("DDD", 4, "Beta", "beta", q=times))
    second = _session("Q", _row("AAA", 1, "Beta", "beta", q=times), _row("CCC", 3, "Beta", "beta", q=times),
                      _row("BBB", 2, q=times), _row("DDD", 4, q=times), round_number=2)
    pairs = compare_teammates([first, second], ranks)
    assert {(p.team_name, p.driver_a, p.driver_b) for p in pairs} == {
        ("Alpha", "BBB", "AAA"), ("Beta", "CCC", "DDD"), ("Beta", "AAA", "CCC"), ("Alpha", "BBB", "DDD")}
    original = next(p for p in pairs if (p.driver_a, p.driver_b) == ("BBB", "AAA"))
    # A is BBB, who was slower, so the AAA time is faster and the gap is negative.
    assert original.sessions[0].winner == "b"
    assert original.sessions[0].gap_seconds == pytest.approx(-1)


def test_absent_partner_is_inferred_only_from_an_unambiguous_weekend():
    times = (90, None, None)
    q = _session("Q", _row("AAA", 1, q=times), _row("BBB", 2, q=times))
    race = _session("R", _race_row("BBB", 2, 1, points=25))
    pairs = compare_teammates([q, race], {"AAA": 0, "BBB": 1})
    assert [(p.driver_a, p.driver_b) for p in pairs] == [("AAA", "BBB")]
    item = pairs[0].sessions[1]
    assert (item.a, item.b.driver, item.reason, item.winner) == (None, "BBB", "result_missing", None)
    assert summarize(pairs[0], "R").points_sessions == 0

    other_weekend = _session("R", _race_row("BBB", 2, 1), round_number=2)
    sq = _session("SQ", _row("CCC", 3, q=times), _row("BBB", 2, q=times))
    for sessions, lone_round in (([q, other_weekend], 2), ([q, sq, race], 1)):
        lone = [p for p in compare_teammates(sessions) if p.driver_b is None]
        assert [(p.driver_a, p.sessions[0].round_number, p.sessions[0].reason) for p in lone] == [
            ("BBB", lone_round, "result_missing")]


def test_blank_team_id_is_resolved_by_team_name():
    session = _session("Q", _row("AAA", 1, q=(90, None, None)), _row("BBB", 2, team_id="", q=(91, None, None)))
    later = _session("Q", _row("AAA", 1, team_id=None, q=(90, None, None)),
                     _row("BBB", 2, team_id=None, q=(91, None, None)), round_number=2)
    assert _only_item(session, later).winner == "a"


def test_team_color_comes_from_a_row_that_has_one():
    times = (90, None, None)
    first = _session("Q", *(_row(name, n, q=times) | {"TeamColor": None} for n, name in ((1, "AAA"), (2, "BBB"))))
    second = _session("Q", _row("AAA", 1, q=times), _row("BBB", 2, q=times), round_number=2)
    assert compare_teammates([first, second])[0].team_color == "112233"


def test_three_cars_are_excluded():
    session = _session("R", *(_race_row(name, n, n, points=1) for n, name in enumerate(("AAA", "BBB", "CCC"), 1)))
    pair = compare_teammates([session])[0]
    total = summarize(pair, "R")
    assert pair.sessions[0].reason == "more_than_two_cars"
    assert (total.compared, total.points_sessions) == (0, 0)


def test_report_labels_escaping_failures_and_offline():
    team, event = "A<b> & Co", "<script>alert(1)</script> GP"
    sessions = [
        _session("SQ", _row("<A>", 1, team, q=(90, 89, 88)), _row("BBB", 2, team, q=(91, 90, 89)),
                 event=event, provisional=True),
        collect_session(2, "Broken <GP>", "R", None),
    ]
    assert sessions[1].failed
    pairs = compare_teammates(sessions[:1])
    figure = build_gap_figure(pairs)
    html = render_teammate_section(sessions, pairs, figure.to_html(full_html=False, include_plotlyjs=False))
    section = render_teammate_section(sessions, pairs)
    assert "SQ3: +1.000 s" in section
    assert "R1 &lt;script&gt;alert(1)&lt;/script&gt; GP" in section
    assert "R2 Broken &lt;GP&gt; 決勝" in section
    assert "A&lt;b&gt; &amp; Co" in section and "&lt;A&gt;" in section
    for raw in (team, event, "<A>", "Broken <GP>"):
        assert raw not in html
    assert "†" in section
    assert not re.search(r"https?://", html)


def test_no_gap_has_no_figure_and_no_sessions_has_no_section():
    pairs = compare_teammates([_session("Q", _row("AAA", 1), _row("BBB", 2))])
    assert build_gap_figure(pairs) is None
    assert build_gap_figure(()) is None
    assert render_teammate_section([], ()) == ""


class _UnloadedSession:
    def __init__(self, *, results=None, laps=None):
        self._results, self._laps = results, laps

    def load(self, **kwargs):
        pass

    def get_driver(self, number):
        raise DataNotLoadedError()

    @property
    def results(self):
        if self._results is None:
            raise DataNotLoadedError()
        return self._results

    @property
    def laps(self):
        if self._laps is None:
            raise DataNotLoadedError()
        return self._laps


def test_unavailable_laps_keep_the_result_comparison():
    results = pandas.DataFrame([_race_row("AAA", 1, 1), _race_row("BBB", 2, 2)])
    record = getattr(analyze_season, "_collect_teammates")(
        _UnloadedSession(results=results), 1, "Example GP", "R", False, MagicMock())
    assert not record.failed
    assert _only_item(record).winner == "a"


def test_season_without_race_results_embeds_plotly_and_lists_failed_session():
    results = pandas.DataFrame([_row("AAA", 1, q=(90, None, None)), _row("BBB", 2, q=(91, None, None))])
    schedule = pandas.DataFrame([{"RoundNumber": 1, "EventName": "Example GP",
                                  "Session1": "Sprint Qualifying", "Session2": "Qualifying"}])
    sessions = [_UnloadedSession(), _UnloadedSession(results=results)]
    with (patch.object(analyze_season.config_module, "load_config") as config,
          patch.object(analyze_season.config_module, "fast_f1"),
          patch.object(analyze_season.fastf1, "get_event_schedule", return_value=schedule),
          patch.object(analyze_season.fastf1, "get_session", side_effect=sessions),
          patch.object(analyze_season, "__season_driver_order", return_value=[]),
          patch.object(analyze_season, "__save_season_report") as save):
        config.return_value.get_year.return_value = 2025
        getattr(analyze_season, "__main")()
    html = save.call_args.kwargs["teammate_html"]
    assert "R1 Example GP スプリント予選" in html.split("セッション（1）", 1)[1].split("</details>", 1)[0]
    assert "plotly.js v" in html
    assert "<script src=" not in html


def test_results_without_laps_follow_points_order_and_embed_plotly_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    qualifying = pandas.DataFrame([_row("AAA", 1, q=(91, None, None)), _row("ZZZ", 2, q=(90, None, None))])
    race = pandas.DataFrame([_race_row("AAA", 1, 2, GridPosition=2), _race_row("ZZZ", 2, 1, points=25, GridPosition=1)])
    schedule = pandas.DataFrame([{"RoundNumber": 1, "EventName": "Example GP", "Location": "Example",
                                  "Session1": "Qualifying", "Session2": "Race"}])
    with (patch.object(analyze_season.config_module, "load_config") as config,
          patch.object(analyze_season.config_module, "fast_f1"),
          patch.object(analyze_season.fastf1, "get_event_schedule", return_value=schedule),
          patch.object(analyze_season.fastf1, "get_session",
                       side_effect=[_UnloadedSession(results=qualifying), _UnloadedSession(results=race)]),
          patch.object(analyze_season.go.Figure, "to_image", return_value=b"png"),
          patch.object(analyze_season, "__render_events", return_value=b"png")):
        config.return_value.get_year.return_value = 2017
        getattr(analyze_season, "__main")()
    html = (tmp_path / "reports/2017/season.html").read_text(encoding="utf-8")
    assert "<option value='0'>Alpha: ZZZ – AAA</option>" in html
    assert "+1.000 s" in html
    assert html.count("plotly.js v") == 1
    assert html.index("plotly.js v") < html.index("id='season-teammates'")
