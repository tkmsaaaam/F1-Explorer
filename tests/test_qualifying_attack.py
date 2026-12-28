"""Tests for qualifying attack-lap execution (Q-27)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from f1_explorer.visualizations import qualifying_attack as attack
from f1_explorer.visualizations.qualifying_attack import (
    advancing_cars, build_attack_figure, compute_attacks, flying_laps,
)
from f1_explorer.visualizations.qualifying_attack_report import attack_details


def _lap(number=1, lap=1, seconds=90.0, sectors=(30.0, 30.0, 30.0), *, pit_in=None, pit_out=None,
         deleted=False, accurate=True, name=None) -> dict:
    def delta(value):
        return pd.NaT if value is None else pd.Timedelta(seconds=value)

    return {
        "DriverNumber": str(number), "Driver": name or f"D{number}", "LapNumber": lap, "LapTime": delta(seconds),
        "Sector1Time": delta(sectors[0]), "Sector2Time": delta(sectors[1]), "Sector3Time": delta(sectors[2]),
        "PitInTime": delta(pit_in), "PitOutTime": delta(pit_out), "Deleted": deleted, "IsAccurate": accurate,
    }


def _compute(*periods, results=None, entrants=12, prefix="Q"):
    labelled = [(f"{prefix}{index + 1}", None if rows is None else pd.DataFrame(rows))
                for index, rows in enumerate(periods)]
    labelled += [(f"{prefix}{index + 1}", None) for index in range(len(labelled), 3)]
    return compute_attacks(labelled, results, entrants, {})


def _field(count=12):
    """One lap per car; car N takes 80 + N seconds."""
    return [_lap(number, seconds=80.0 + number, sectors=((80.0 + number) / 3,) * 3) for number in range(1, count + 1)]


def _results(times, column="Q1"):
    return pd.DataFrame({"DriverNumber": [str(n) for n in times],
                         column: [pd.Timedelta(seconds=s) for s in times.values()]})


def _row(segment, number=1):
    return next(row for row in segment.rows if row.driver_number == str(number))


def _cells(segment, number=1):
    values = build_attack_figure([segment]).data[0].cells.values
    index = [row.driver_number for row in segment.rows].index(str(number))
    return [column[index] for column in values]


def test_attacks_exclude_pit_and_untimed_laps_and_apply_107_percent():
    laps = flying_laps(pd.DataFrame([
        _lap(lap=1, seconds=100, deleted=True),  # deleted laps still set the reference
        _lap(lap=2, seconds=107), _lap(lap=3, seconds=107.01),
        _lap(lap=4, seconds=50, pit_in=1), _lap(lap=5, seconds=50, pit_out=1), _lap(lap=6, seconds=None),
    ]))
    assert [(lap.lap_number, lap.reasons) for lap in laps] == [
        (1, ("deleted",)), (2, ()), (3, ("not_attack",))]


@pytest.mark.parametrize("missing", [None, float("nan"), pd.NA])
def test_missing_flags_are_not_deleted_and_not_accurate(missing):
    (lap,) = flying_laps(pd.DataFrame([_lap(deleted=missing, accurate=missing)], dtype=object))
    assert not lap.deleted
    assert lap.reasons == ("inaccurate",)


@pytest.mark.parametrize("column", ["absent", "all_missing"])
def test_deleted_count_is_unknown_without_deletion_data(column):
    frame = pd.DataFrame([_lap(deleted=None)])
    if column == "absent":
        frame = frame.drop(columns="Deleted")
    (segment,) = compute_attacks([("Q1", frame), ("Q2", None), ("Q3", None)], None, 12, {})
    assert _row(segment).deleted is None
    assert _cells(segment)[2] == "1 / —"


def test_ideal_uses_slow_accurate_undeleted_sectors_and_losses_sum_to_gap():
    (segment,) = _compute([
        _lap(lap=1, seconds=90, sectors=(30, 30, 30)),
        _lap(lap=2, seconds=120, sectors=(29, 55, 36)),  # abandoned lap with a best sector
        _lap(lap=3, seconds=89, sectors=(28, 28, 33), deleted=True),
        _lap(lap=4, seconds=90.5, sectors=(27, 27, 36.5), accurate=False),
    ])
    row = _row(segment)
    assert (row.metrics.best, row.metrics.ideal, row.metrics.ideal_gap) == (90, 89, 1)
    assert row.metrics.sector_losses == (1, 0, 0)
    assert sum(row.metrics.sector_losses) == pytest.approx(row.metrics.ideal_gap)
    assert (row.metrics.valid, row.deleted) == (1, 1)


def test_inaccurate_fastest_lap_keeps_rank_and_time_but_hides_ideal_comparison():
    (segment,) = _compute([_lap(lap=1, seconds=90), _lap(lap=2, seconds=89, accurate=False)])
    row = _row(segment)
    assert (row.rank, row.segment_time, row.metrics.best) == (1, 89, 90)
    assert row.metrics.ideal_gap is None and row.metrics.sector_losses == (None, None, None)
    assert build_attack_figure([segment]).data[0].header.values[3] == "区分タイム [s]"
    assert _cells(segment)[3:8] == ["89.000", "—", "—", "—", "—"]


def test_missing_sector_stays_missing():
    (segment,) = _compute([_lap(sectors=(30, None, 30))])
    row = _row(segment)
    assert row.metrics.ideal is None and row.metrics.ideal_gap is None
    assert row.metrics.sector_losses == (0, None, 0)
    assert _cells(segment)[4:8] == ["—", "0.000", "—", "0.000"]


@pytest.mark.parametrize(("seconds", "deleted", "expected", "shown"), [
    ([91, 90, 89], False, 1, "+1.000"),
    ([90, 91], False, -1, "-1.000"),
    ([90, 89], True, None, "削除"),
    ([90], False, None, "—"),
])
def test_final_improvement(seconds, deleted, expected, shown):
    rows = [_lap(lap=i + 1, seconds=s, deleted=deleted and i == len(seconds) - 1)
            for i, s in enumerate(seconds)]
    rows.append(_lap(lap=9, seconds=130))  # cool-down lap is not the last attack
    (segment,) = _compute(rows)
    assert _row(segment).metrics.final_improvement == expected
    assert _cells(segment)[8] == shown


def test_final_attack_is_unknown_when_a_lap_number_is_missing():
    rows = [_lap(lap=None, seconds=91), _lap(lap=2, seconds=90), _lap(lap=3, seconds=89, deleted=True)]
    (segment,) = _compute(rows)
    assert _row(segment).metrics.final_improvement is None
    assert _cells(segment)[8] == "—"


def test_repeatability_is_median_minus_min_over_valid_attacks():
    rows = [_lap(lap=i + 1, sectors=(s, 30, None)) for i, s in enumerate((30.0, 30.2, 31.0))]
    rows.append(_lap(lap=4, sectors=(20, 20, 20), deleted=True))
    (segment,) = _compute(rows)
    assert _row(segment).metrics.repeatability == (pytest.approx(0.2), 0, None)
    (single,) = _compute([_lap()])
    assert _row(single).metrics.repeatability == (None, None, None)


@pytest.mark.parametrize(("entrants", "q1", "q2"), [
    (22, 16, 10), (21, 16, 10), (20, 15, 10), (19, 15, 10), (10, None, None), (9, None, None),
])
def test_advancing_cars(entrants, q1, q2):
    assert [advancing_cars(entrants, index) for index in range(3)] == [q1, q2, None]


def test_lap_times_override_results_which_fill_the_gaps():
    rows = _field(3) + [_lap(1, lap=2, seconds=70, deleted=True), _lap(4, seconds=None), _lap(5, deleted=True)]
    (segment,) = _compute(rows, results=_results({1: 99, 4: 84, 6: 85}))
    assert [_row(segment, n).segment_time for n in (1, 4, 5, 6)] == [81, 84, None, 85]
    assert _row(segment, 5).rank is None


def test_official_time_wins_when_deletion_data_is_missing():
    rows = [_lap(1, seconds=79, deleted=None), _lap(2, seconds=81, deleted=None), _lap(3, seconds=82)]
    (segment,) = _compute(rows, results=_results({1: 80, 3: 83}))
    assert [_row(segment, n).segment_time for n in (1, 2, 3)] == [80, 81, 82]
    # The fastest lap may be deleted, so it is not compared with the official time.
    assert _cells(segment, 1)[2:8] == ["1 / —", "80.000", "—", "—", "—", "—"]


def test_disqualified_car_missing_from_results_still_sets_the_order():
    (segment,) = _compute(_field(), results=_results({n: 80 + n for n in range(2, 13)}))
    assert _row(segment, 1).rank == 1
    assert (segment.cutline.rank, segment.cutline.seconds, segment.cutline.driver_name) == (11, 91, "D11")
    assert _row(segment, 11).advanced is True
    assert (_row(segment, 12).advanced, _row(segment, 12).cutline_gap) == (False, 1)
    assert _cells(segment, 12)[12:] == ["+1.000", "敗退"]


def test_eliminated_car_whose_ideal_beats_the_cutline_is_marked():
    rows = _field() + [_lap(12, lap=2, seconds=93, sectors=(29, 29, 29))]
    (segment,) = _compute(rows)
    assert _cells(segment, 12)[13] == "敗退（理論ベストは突破圏内）"


@pytest.mark.parametrize(("first", "second", "entrants", "reason"), [
    (_field(), None, 10, "no_cutline"),
    (_field(5), None, 12, "too_few_times"),
    (_field(), [_lap(12)], 12, "inconsistent_advancers"),
])
def test_cutline_reasons(first, second, entrants, reason):
    segment = _compute(first, second, entrants=entrants)[0]
    assert (segment.cutline.reason, segment.cutline.seconds) == (reason, None)
    assert all(row.advanced is None and row.cutline_gap is None for row in segment.rows)


def test_unheld_segment_is_skipped_and_menu_keeps_sprint_labels():
    segments = _compute(_field(), None, _field(3), prefix="SQ")
    assert [segment.label for segment in segments] == ["SQ1", "SQ3"]
    assert segments[-1].cutline.reason == "no_cutline"
    buttons = build_attack_figure(segments).layout.updatemenus[0].buttons
    assert [button.label for button in buttons] == ["SQ1", "SQ3"]
    for button, count in zip(buttons, (12, 3)):
        columns = button.args[0]["cells.values"][0]
        assert len(columns) == 14
        assert {len(column) for column in columns} == {count}


@pytest.mark.parametrize("rows", [None, [], [_lap(seconds=None)], [_lap(pit_out=1)]])
def test_execute_saves_nothing_without_periods_or_attacks(monkeypatch, tmp_path, rows):
    save = MagicMock()
    monkeypatch.setattr(attack, "save_plotly", save)
    laps = None if rows is None else pd.DataFrame(rows)
    session = SimpleNamespace(results=pd.DataFrame(), drivers=["1"])
    attack.execute(session, MagicMock(), tmp_path, periods=[("Q1", laps), ("Q2", None), ("Q3", None)])
    save.assert_not_called()


def test_execute_saves_the_card(monkeypatch, tmp_path):
    save = MagicMock()
    monkeypatch.setattr(attack, "save_plotly", save)
    session = SimpleNamespace(results=pd.DataFrame(), drivers=["1"])
    attack.execute(session, MagicMock(), tmp_path,
                   periods=[("Q1", pd.DataFrame([_lap()])), ("Q2", None), ("Q3", None)])
    assert save.call_args.args[1] == tmp_path / "attack_execution.png"


def test_details_escape_names_and_list_evidence():
    rows = _field() + [_lap(1, lap=2, seconds=70, deleted=True, name="<b>x</b>")]
    rows[0]["Driver"] = "<b>x</b>"
    segments = _compute(rows, results=_results({1: 75}))
    html = attack_details(build_attack_figure(segments).layout.meta)
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt; (1)" in html
    assert "<td>Q1</td><td>11</td><td>91.000</td><td>D11</td><td>なし</td>" in html
    assert "[deleted]" in html
    assert "<td>81.000</td><td>75.000</td>" in html
    short = attack_details(build_attack_figure(_compute(_field(2))).layout.meta)
    assert "[too_few_times]" in short
    assert attack_details({}) == ""
