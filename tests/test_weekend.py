from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from f1_explorer.visualizations import weekend


def _session(name="Practice 1", status="Finished", root=None):
    session = Mock()
    session.name = name
    session.event = SimpleNamespace(year=2026, RoundNumber=13, Location="Baku", EventFormat="conventional")
    session.api_path = "/static/2026/2026-06-12_Canadian_Grand_Prix/2026-06-12_Practice_1/"
    session.session_status = pd.DataFrame({"Status": [status]})
    return session


def _aggregate(complete=True) -> weekend.TyreAggregate:
    return {
        "drivers": {"AAA": {"Sessions": ["FP1"], "Compounds": ["SOFT"]}},
        "order": ["AAA"], "figure_names": ["AAA"], "sprint": False,
        "event": {"year": 2026, "round": 13, "location": "Baku"},
        "complete": complete,
        "session_signatures": {"FP1": "session"},
    }


class _FakeWeekendSession:
    def __init__(self, name, *, status="Finished", date=None, abbreviations=("AAA",)):
        self.name = name
        self.date = date or weekend.datetime.datetime(2026, 1, 1)
        self.load_count = 0
        self.event = SimpleNamespace(year=2026, RoundNumber=13, Location="Baku",
                                     EventFormat="conventional")
        self.results = SimpleNamespace(Abbreviation=list(abbreviations))
        self.drivers = list(abbreviations)
        self.laps = _FakeLaps(pd.DataFrame({"Driver": list(abbreviations),
                                            "FreshTyre": [True] * len(abbreviations),
                                            "Stint": [1] * len(abbreviations),
                                            "Compound": ["SOFT"] * len(abbreviations)}))
        self.session_status = pd.DataFrame({"Status": [status]})
        self.api_path = f"/static/2026/event/{name}/"

    def load(self, **kwargs):
        self.load_count += 1
        self.loaded_messages = kwargs.get("messages", True)

    def get_driver(self, abbreviation):
        return SimpleNamespace(Abbreviation=abbreviation)


class _FakeLaps:
    def __init__(self, frame):
        self.frame = frame

    def pick_drivers(self, driver):
        return self.frame[self.frame["Driver"] == driver]


class _FakeEvent(dict):
    def __init__(self, sessions):
        sessions = list(sessions)
        super().__init__(year=2026, RoundNumber=13, Location="Baku",
                         EventFormat="conventional",
                         **{f"Session{slot}": name for slot, name in enumerate(sessions, 1)})
        self.sessions = sessions
        self.year = 2026
        self.RoundNumber = 13
        self.Location = "Baku"
        self.EventFormat = "conventional"

    def get_session(self, slot):
        return self.sessions[slot - 1]


def _snapshot_session(name="Practice 1", *, rows=None, results=("AAA",), session_names=("Practice 1",)):
    session = _FakeWeekendSession(name, abbreviations=results)
    event = _FakeEvent(session_names)
    event.sessions = [session if scheduled_name == name else None for scheduled_name in session_names]
    session.event = event
    if rows is not None:
        session.drivers = list(dict.fromkeys(row[0] for row in rows))
        session.laps = _FakeLaps(pd.DataFrame(rows, columns=["Driver", "FreshTyre", "Stint", "Compound"]))
    return session


def test_figure_reuses_captured_driver_column_order() -> None:
    aggregate = _aggregate()
    aggregate["drivers"]["BBB"] = {"Sessions": ["Q"], "Compounds": ["HARD"]}
    aggregate["figure_names"] = ["AAA", "BBB"]
    figure = weekend.make_tyre_figure(aggregate)
    assert list(figure.data[0].header.values) == ["AAA", "BBB"]


def test_tyre_snapshot_reuses_current_session_skips_future_and_loads_started_siblings() -> None:
    current = _FakeWeekendSession("Practice 1")
    future = _FakeWeekendSession("Practice 2", date=weekend.datetime.datetime(2027, 1, 1),
                                 abbreviations=("AAA", "BBB"))
    qualifying = _FakeWeekendSession("Qualifying", abbreviations=("AAA", "BBB"))
    race = _FakeWeekendSession("Race", status="Started", abbreviations=("AAA",))
    event = _FakeEvent(["Practice 1", "Practice 2", "Qualifying", "Race"])
    event.sessions = [current, future, qualifying, race]
    current.event = event

    snapshot = weekend.collect_tyre_snapshot(current, Mock())
    assert snapshot.aggregate is not None
    assert snapshot.aggregate["complete"] is False
    assert snapshot.fingerprint is not None
    assert current.load_count == 0
    assert future.load_count == 0
    assert qualifying.load_count == 1
    assert qualifying.loaded_messages
    assert race.load_count == 1
    assert "BBB" in snapshot.aggregate["drivers"]


def test_tyre_snapshot_fingerprint_changes_for_compound_correction_at_same_count() -> None:
    rows = [("AAA", True, 1, "SOFT")]
    session = _snapshot_session(rows=rows)
    before = weekend.collect_tyre_snapshot(session, Mock())
    session.laps = _FakeLaps(pd.DataFrame(
        [("AAA", True, 1, "HARD")], columns=["Driver", "FreshTyre", "Stint", "Compound"]
    ))
    after = weekend.collect_tyre_snapshot(session, Mock())
    assert before.fingerprint is not None
    assert after.fingerprint is not None
    assert before.fingerprint != after.fingerprint


def test_tyre_snapshot_fingerprint_changes_when_driver_column_order_changes() -> None:
    session = _snapshot_session(rows=[("AAA", True, 1, "SOFT"), ("BBB", True, 1, "HARD")],
                                results=("AAA", "BBB"))
    before = weekend.collect_tyre_snapshot(session, Mock())
    session.results = SimpleNamespace(Abbreviation=["BBB", "AAA"])
    after = weekend.collect_tyre_snapshot(session, Mock())
    assert before.aggregate is not None and after.aggregate is not None
    assert before.aggregate["figure_names"] == ["AAA", "BBB"]
    assert after.aggregate["figure_names"] == ["BBB", "AAA"]
    assert before.fingerprint != after.fingerprint


def test_tyre_snapshot_uses_deterministic_fallback_driver_order() -> None:
    session = _snapshot_session(rows=[("ZZZ", True, 1, "HARD"), ("BBB", True, 1, "SOFT"),
                                      ("AAA", True, 1, "MEDIUM")],
                                results=("AAA",))
    snapshot = weekend.collect_tyre_snapshot(session, Mock())
    assert snapshot.aggregate is not None
    assert snapshot.aggregate["figure_names"] == ["AAA", "ZZZ", "BBB"]
    assert list(weekend.make_tyre_figure(snapshot.aggregate).data[0].header.values) == ["AAA", "ZZZ", "BBB"]


def test_tyre_snapshot_fingerprint_tracks_compound_allocation(monkeypatch) -> None:
    session = _snapshot_session(rows=[("AAA", True, 1, "SOFT")])
    before = weekend.collect_tyre_snapshot(session, Mock())
    monkeypatch.setattr(weekend.constants, "compound_counts", {**weekend.constants.compound_counts, "SOFT": 9})
    after = weekend.collect_tyre_snapshot(session, Mock())
    assert before.fingerprint is not None and after.fingerprint is not None
    assert before.fingerprint != after.fingerprint


def test_tyre_snapshot_distinguishes_known_empty_from_failed_started_session() -> None:
    current = _snapshot_session(rows=[], results=(), session_names=("Practice 1", "Qualifying"))
    sibling = _snapshot_session("Qualifying", rows=[], results=(), session_names=("Practice 1", "Qualifying"))
    sibling.event = current.event
    # The scheduled qualifying session has started and loaded successfully, but has no tyre records.
    current.event.sessions[1] = sibling
    known_empty = weekend.collect_tyre_snapshot(current, Mock())
    assert known_empty.aggregate is None
    assert known_empty.fingerprint is not None

    def fail_load(**kwargs):
        raise RuntimeError("partial load")

    sibling.load = fail_load
    unknown = weekend.collect_tyre_snapshot(current, Mock())
    assert unknown.aggregate is None
    assert unknown.fingerprint is None


def test_tyre_snapshot_discovers_sprint_schedule_slots() -> None:
    names = ("Practice 1", "Sprint Qualifying", "Sprint", "Qualifying", "Race")
    sessions = {name: _FakeWeekendSession(name) for name in names}
    current = sessions["Sprint Qualifying"]
    event = _FakeEvent(names)
    event.EventFormat = "sprint_qualifying"
    event["EventFormat"] = "sprint_qualifying"
    event.sessions = [sessions[name] for name in names]
    for session in sessions.values():
        session.event = event

    snapshot = weekend.collect_tyre_snapshot(current, Mock())
    assert snapshot.aggregate is not None
    assert snapshot.fingerprint is not None
    assert set(snapshot.aggregate["session_signatures"]) == {"FP1", "SQ", "S", "Q", "R"}
    assert snapshot.aggregate["sprint"] is True


def test_tyre_snapshot_requires_recognized_schedule_slots() -> None:
    current = _snapshot_session(session_names=("Practice 1", "Warm Up"))
    snapshot = weekend.collect_tyre_snapshot(current, Mock())
    assert snapshot.aggregate is not None
    assert snapshot.fingerprint is None


@pytest.mark.parametrize(
    ("statuses", "complete"),
    [
        (["Finished"], True),
        (["Started", "Finished", "Finalised"], True),
        (["Started", "Finished", "Finalised", "Ends"], True),
        (["Started", "Finished", "Started", "Ends"], False),
        (["Started", "Finished", "Started"], False),
        (["Started", "Ends"], False),
    ],
)
def test_finished_status_requires_latest_terminal_evidence(statuses, complete) -> None:
    session = _session()
    session.session_status = pd.DataFrame({"Status": statuses})
    assert weekend._session_is_complete(session) is complete


@pytest.mark.parametrize(
    ("flags", "stints", "compounds", "expected_rows"),
    [
        pytest.param(
            pd.Series([True, False, True, True]), [1, 1, 2, 2],
            ["HARD", "HARD", "SOFT", "SOFT"], [(1, "HARD"), (2, "SOFT")],
            id="plain-bool",
        ),
        pytest.param(
            pd.Series([None, True, True, None], dtype=object), [1, 1, 2, 2],
            ["HARD", "HARD", "SOFT", "SOFT"], [(1, "HARD"), (2, "SOFT")],
            id="missing-rows-inside-stints",
        ),
        pytest.param(
            pd.Series([pd.NA, False, True, True], dtype="boolean"), [1, 1, 2, 2],
            ["HARD", "HARD", "SOFT", "SOFT"], [(2, "SOFT")],
            id="nullable-boolean-NA",
        ),
        pytest.param(
            pd.Series([True, "yes", False, False], dtype=object), [1, 2, 3, 4],
            ["HARD", "MEDIUM", "SOFT", "INTER"], [(1, "HARD")],
            id="truthy-string-not-true",
        ),
        pytest.param(
            pd.Series([float("nan")] * 4), [1, 1, 2, 2],
            ["HARD", "HARD", "SOFT", "SOFT"], [],
            id="float-all-missing",
        ),
        pytest.param(
            pd.Series([], dtype=object), [],
            [], [],
            id="empty",
        ),
    ],
)
def test_fresh_tyre_requires_explicit_true(flags, stints, compounds, expected_rows):
    frame = pd.DataFrame({
        "Driver": ["AAA"] * len(flags), "FreshTyre": flags,
        "Stint": stints, "Compound": compounds,
    })
    canonical = pd.DataFrame({
        "Driver": ["AAA"] * len(expected_rows),
        "FreshTyre": [True] * len(expected_rows),
        "Stint": [stint for stint, _compound in expected_rows],
        "Compound": [compound for _stint, compound in expected_rows],
    })
    session = _snapshot_session(rows=[
        ("AAA", flag, stint, compound)
        for flag, stint, compound in zip(flags, stints, compounds)
    ])
    canonical_session = _snapshot_session(rows=[
        ("AAA", True, stint, compound) for stint, compound in expected_rows
    ])
    assert (weekend._loaded_session_signature(session)
            == weekend._loaded_session_signature(canonical_session))

    aggregate = weekend.collect_tyre_snapshot(session, Mock()).aggregate
    if not expected_rows:
        assert aggregate is None
    else:
        assert aggregate["drivers"] == {
            "AAA": {
                "Compounds": [compound for _stint, compound in expected_rows],
                "Sessions": ["FP1"] * len(expected_rows),
            },
        }


def test_fresh_tyre_keeps_explicit_true_row_after_missing_flag() -> None:
    session = _snapshot_session(rows=[
        ("AAA", None, 1, "SOFT"),
        ("AAA", True, 1, "HARD"),
    ])
    canonical_session = _snapshot_session(rows=[("AAA", True, 1, "HARD")])

    aggregate = weekend.collect_tyre_snapshot(session, Mock()).aggregate
    canonical = weekend.collect_tyre_snapshot(canonical_session, Mock()).aggregate
    assert aggregate is not None
    assert canonical is not None
    assert aggregate["session_signatures"]["FP1"] == canonical["session_signatures"]["FP1"]

    compounds = ["HARD"]
    expected_counts = [
        f"{compounds.count(compound)}({weekend.constants.compound_counts.get(compound, 0)})"
        for compound in weekend.constants.compound_color
    ]
    table, = weekend.make_tyre_figure(aggregate).data
    assert list(table.cells.values[0]) == expected_counts + ["FP1"]
    assert table.cells.fill.color[0][len(weekend.constants.compound_color)] == weekend.constants.compound_color["HARD"]
