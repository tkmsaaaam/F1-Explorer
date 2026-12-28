"""Season-long teammate comparison built from session results and race laps.

Collection turns each loaded session into plain records; every comparison is a
pure function over those records.  A session that cannot be compared keeps a
reason code, so missing data never looks like a win, a loss, or a zero gap.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from math import isfinite
from re import fullmatch
from statistics import median

import pandas

from f1_explorer.scalars import as_float, optional_positive_seconds, positive_integer
from f1_explorer.visualizations.race_pace import PaceLap, classify_laps

SEGMENTS = ("Q1", "Q2", "Q3")
QUALIFYING_CODES = ("Q", "SQ")
RACE_CODES = ("R", "S")
COMPARED_CODES = QUALIFYING_CODES + RACE_CODES
MAX_TYRE_LIFE_DIFFERENCE = 3
MIN_PACE_LAPS = 5
_UNKNOWN_TEXT = {"", "none", "nan", "null", "<na>", "unknown"}
_UNKNOWN_COMPOUNDS = {"", "不明", "NONE", "NAN", "UNKNOWN", "TEST_UNKNOWN"}


@dataclass(frozen=True, slots=True)
class DriverRecord:
    """One driver's row in a session result."""

    driver: str
    number: int | None
    team_id: str | None
    team_name: str
    team_color: str | None
    segments: tuple[float | None, float | None, float | None]
    outcome: str
    status: str
    position: int | None
    points: float | None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One held session; without drivers its results could not be loaded."""

    round_number: int
    event: str
    code: str
    provisional: bool = False
    drivers: tuple[DriverRecord, ...] = ()
    laps: tuple[PaceLap, ...] = ()

    @property
    def failed(self) -> bool:
        return not self.drivers


@dataclass(frozen=True, slots=True)
class PaceComparison:
    """Same-lap, same-compound pace difference (B minus A)."""

    laps: tuple[int, ...]
    median_seconds: float | None
    median_percent: float | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class PairSession:
    """Comparison of one team's two drivers in one session (B minus A)."""

    round_number: int
    event: str
    code: str
    provisional: bool
    a: DriverRecord | None
    b: DriverRecord | None
    reason: str | None
    segment: str | None = None
    gap_seconds: float | None = None
    gap_percent: float | None = None
    winner: str | None = None
    pace: PaceComparison | None = None


@dataclass(frozen=True, slots=True)
class TeammatePair:
    """Every shared session of two drivers in the same team."""

    team_key: str
    team_name: str
    team_color: str | None
    driver_a: str
    driver_b: str | None
    sessions: tuple[PairSession, ...]


@dataclass(frozen=True, slots=True)
class HeadToHead:
    """Totals of one pair for a single session kind."""

    sessions: int
    compared: int
    wins_a: int
    wins_b: int
    ties: int
    reasons: tuple[tuple[str, int], ...]
    provisional: bool
    median_gap_seconds: float | None = None
    median_gap_percent: float | None = None
    segments: tuple[tuple[str, int], ...] = ()
    points_a: float | None = None
    points_b: float | None = None
    points_sessions: int = 0
    pace_sessions: int = 0
    median_pace_seconds: float | None = None
    median_pace_percent: float | None = None


def _text(value: object) -> str | None:
    if value is None or pandas.isna(value):
        return None
    text = str(value).strip()
    return None if text.casefold() in _UNKNOWN_TEXT else text


def _finite(value: object) -> float | None:
    if value is None or pandas.isna(value):
        return None
    try:
        number = as_float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def race_outcome(status: object, classified: object) -> str:
    """Separate finishing from retiring, not starting, and disqualification.

    A car can be classified after covering 90% of the distance without
    reaching the flag, so a numeric classification alone is not a finish.
    """
    text = (_text(status) or "").casefold()
    code = (_text(classified) or "").upper()
    if code in {"D", "E"} or text in {"disqualified", "excluded"}:
        return "disqualified"
    # Ergast also reports "Withdrew" for a car that retired late but was classified.
    if code in {"W", "F"} or (not code.isdigit() and text in {
        "did not start", "withdrew", "withdrawn", "did not qualify", "did not prequalify",
    }):
        return "did_not_start"
    if text in {"finished", "lapped"} or fullmatch(r"\+\s*\d+ laps?", text):
        # FastF1 reports a car still running below 90% distance as Lapped with "R".
        return "not_classified" if code in {"N", "R"} else "finished"
    if code == "N" or text == "not classified":
        return "not_classified"
    return "retired" if text or code == "R" else "unknown"


def _driver_record(row: pandas.Series, race: bool) -> DriverRecord | None:
    number = positive_integer(row.get("DriverNumber"))
    driver = _text(row.get("Abbreviation")) or _text(row.get("DriverId"))
    if driver is None:
        if number is None:
            return None
        driver = str(number)
    team_name = _text(row.get("TeamName"))
    team_id = _text(row.get("TeamId"))
    if team_name is None and team_id is None:
        return None
    segments = (None, None, None) if race else tuple(
        optional_positive_seconds(row.get(segment)) for segment in SEGMENTS)
    return DriverRecord(
        driver=driver,
        number=number,
        team_id=team_id,
        team_name=team_name or team_id or "",
        team_color=_text(row.get("TeamColor")),
        segments=segments,
        outcome=race_outcome(row.get("Status"), row.get("ClassifiedPosition")) if race else "",
        status=_text(row.get("Status")) or "",
        position=positive_integer(row.get("Position")),
        points=_finite(row.get("Points")) if race else None,
    )


def collect_session(
    round_number: int,
    event: str,
    code: str,
    results: pandas.DataFrame | None,
    laps: pandas.DataFrame | None = None,
    *,
    provisional: bool = False,
) -> SessionRecord:
    """Reduce a loaded session to the values needed for the comparison."""
    race = code in RACE_CODES
    drivers = () if results is None else tuple(
        record for _, row in results.iterrows()
        if (record := _driver_record(row, race)) is not None)
    return SessionRecord(
        round_number, event, code, provisional, drivers,
        classify_laps(laps) if race and laps is not None and not laps.empty else ())


def compare_pace(laps_a: Iterable[PaceLap], laps_b: Iterable[PaceLap]) -> PaceComparison:
    """Compare laps driven at the same time on the same compound and tyre age.

    Using the same race lap keeps fuel load and track conditions alike.
    Traffic, car damage, and team orders are not corrected for.
    """
    def usable(laps: Iterable[PaceLap]) -> dict[int, PaceLap]:
        return {
            lap.lap_number: lap for lap in laps
            if not lap.reasons and lap.lap_number is not None and lap.lap_time is not None
            and lap.tyre_life is not None and lap.compound not in _UNKNOWN_COMPOUNDS
        }

    own, other = usable(laps_a), usable(laps_b)
    matched: list[tuple[int, float, float]] = []
    for number in sorted(own.keys() & other.keys()):
        a, b = own[number], other[number]
        if a.compound != b.compound or abs(a.tyre_life - b.tyre_life) > MAX_TYRE_LIFE_DIFFERENCE:
            continue
        difference = b.lap_time - a.lap_time
        matched.append((number, difference, difference / a.lap_time * 100))
    numbers = tuple(number for number, _, _ in matched)
    if len(matched) < MIN_PACE_LAPS:
        return PaceComparison(numbers, None, None, "few_common_laps" if own and other else "no_usable_laps")
    return PaceComparison(numbers, median(item[1] for item in matched),
                          median(item[2] for item in matched), None)


def _compare_qualifying(item: PairSession, a: DriverRecord, b: DriverRecord, has_times: bool) -> PairSession:
    if not has_times:
        return replace(item, reason="session_times_missing")
    for index in reversed(range(len(SEGMENTS))):
        time_a, time_b = a.segments[index], b.segments[index]
        if time_a is None or time_b is None:
            continue
        gap = time_b - time_a
        return replace(item, segment=SEGMENTS[index], gap_seconds=gap, gap_percent=gap / time_a * 100,
                       winner="tie" if gap == 0 else "a" if gap > 0 else "b")
    return replace(item, reason="no_common_segment")


def _compare_race(item: PairSession, a: DriverRecord, b: DriverRecord, laps: Sequence[PaceLap]) -> PairSession:
    item = replace(item, pace=compare_pace(
        (lap for lap in laps if lap.driver_number == a.number),
        (lap for lap in laps if lap.driver_number == b.number)))
    outcomes = {a.outcome, b.outcome}
    # One reason per session: the least race-related cause explains the exclusion.
    for outcome in ("did_not_start", "disqualified", "retired", "not_classified", "unknown"):
        if outcome in outcomes:
            return replace(item, reason=outcome)
    if a.position is None or b.position is None or a.position == b.position:
        return replace(item, reason="position_missing")
    return replace(item, winner="a" if a.position < b.position else "b")


def _team_keys(sessions: Sequence[SessionRecord]) -> dict[str, str]:
    """Map team names to ids: result sources name one team differently."""
    return {driver.team_name: driver.team_id for session in sessions
            for driver in session.drivers if driver.team_id is not None}


def _lineup(session: SessionRecord, team_ids: Mapping[str, str]) -> dict[str, dict[str, DriverRecord]]:
    """Group one session's drivers by team key and driver name."""
    teams: dict[str, dict[str, DriverRecord]] = defaultdict(dict)
    for driver in session.drivers:
        teams[driver.team_id or team_ids.get(driver.team_name, driver.team_name)][driver.driver] = driver
    return teams


def compare_teammates(
    sessions: Sequence[SessionRecord], driver_rank: Mapping[str, int] | None = None,
) -> tuple[TeammatePair, ...]:
    """Pair drivers by team in each session and compare every pair.

    Pairs are formed per session, so a substitution or a mid-season move
    starts another pair.  When a result holds one car of a team, the absent
    partner is taken from the same weekend's other sessions if unambiguous.
    """
    ranks = driver_rank or {}
    team_ids = _team_keys(sessions)

    def order(name: str) -> tuple[int, str]:
        return ranks.get(name, len(ranks)), name

    lineups = [_lineup(session, team_ids) for session in sessions]
    partners: dict[tuple[int, str, str], set[str]] = defaultdict(set)
    for session, teams in zip(sessions, lineups):
        for key, members in teams.items():
            if len(members) == 2:
                first, second = members
                partners[(session.round_number, key, first)].add(second)
                partners[(session.round_number, key, second)].add(first)

    collected: dict[tuple[str, str, str | None], list[PairSession]] = defaultdict(list)
    display: dict[str, DriverRecord] = {}
    for session, teams in zip(sessions, lineups):
        has_times = any(time is not None for driver in session.drivers for time in driver.segments)
        for key, members in teams.items():
            for member in members.values():
                # Some result sources omit the color; prefer a row that has one.
                if key not in display or (display[key].team_color is None and member.team_color is not None):
                    display[key] = member
            names: list[str | None] = [*sorted(members, key=order)]
            reason = "more_than_two_cars" if len(names) > 2 else None
            if len(members) == 1:
                own = next(iter(members))
                candidates = partners[(session.round_number, key, own)]
                names = [*sorted([own, *candidates], key=order)] if len(candidates) == 1 else [own, None]
                reason = "result_missing"
            a = members.get(names[0]) if names[0] is not None else None
            b = members.get(names[1]) if names[1] is not None else None
            item = PairSession(session.round_number, session.event, session.code, session.provisional, a, b, reason)
            if reason is None and a is not None and b is not None:
                item = (_compare_qualifying(item, a, b, has_times) if session.code in QUALIFYING_CODES
                        else _compare_race(item, a, b, session.laps))
            pair_name = " / ".join(str(name) for name in names[1:]) if len(names) > 2 else names[1]
            collected[(key, str(names[0]), pair_name)].append(item)

    team_rank = {key: min(order(name) for team, a, b in collected if team == key
                          for name in (a, b) if name is not None) for key, _, _ in collected}
    return tuple(
        TeammatePair(key, display[key].team_name, display[key].team_color, a, b, tuple(items))
        for (key, a, b), items in sorted(
            collected.items(),
            key=lambda item: (team_rank[item[0][0]], item[0][0], -len(item[1]), order(item[0][1]), item[0][2] or "")))


def summarize(pair: TeammatePair, code: str) -> HeadToHead | None:
    """Total one pair's sessions of a kind, or None when there were none."""
    sessions = [item for item in pair.sessions if item.code == code]
    if not sessions:
        return None
    compared = [item for item in sessions if item.winner is not None]
    winners = Counter(item.winner for item in compared)
    reasons = Counter(item.reason for item in sessions if item.reason is not None)
    gaps = [(item.gap_seconds, item.gap_percent) for item in compared
            if item.gap_seconds is not None and item.gap_percent is not None]
    segments = Counter(item.segment for item in compared if item.segment is not None)
    scored = [(item.a.points, item.b.points) for item in sessions
              if item.a is not None and item.b is not None and item.reason != "more_than_two_cars"
              and item.a.points is not None and item.b.points is not None]
    paces = [(item.pace.median_seconds, item.pace.median_percent) for item in sessions
             if item.pace is not None and item.pace.median_seconds is not None
             and item.pace.median_percent is not None]
    return HeadToHead(
        sessions=len(sessions), compared=len(compared),
        wins_a=winners["a"], wins_b=winners["b"], ties=winners["tie"],
        reasons=tuple(sorted(reasons.items())),
        provisional=any(item.provisional for item in sessions),
        median_gap_seconds=median(gap[0] for gap in gaps) if gaps else None,
        median_gap_percent=median(gap[1] for gap in gaps) if gaps else None,
        segments=tuple((name, segments[name]) for name in reversed(SEGMENTS) if segments[name]),
        points_a=sum(item[0] for item in scored) if scored else None,
        points_b=sum(item[1] for item in scored) if scored else None,
        points_sessions=len(scored), pace_sessions=len(paces),
        median_pace_seconds=median(pace[0] for pace in paces) if paces else None,
        median_pace_percent=median(pace[1] for pace in paces) if paces else None,
    )
