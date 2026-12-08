from collections.abc import Callable
from dataclasses import dataclass
import datetime
import hashlib
import json
from pathlib import Path
from typing import TypedDict

import pandas as pd

import fastf1
import plotly.graph_objects as go
import structlog
from opentelemetry import trace

from f1_explorer import constants
from f1_explorer.sessions import SESSION_TABLE, session_code
from f1_explorer.visualizations.output import save_plotly

tracer = trace.get_tracer(__name__)


class TyreUse(TypedDict):
    Sessions: list[str]
    Compounds: list[str]


class WeekendEvent(TypedDict):
    year: int
    round: int
    location: str


class TyreAggregate(TypedDict):
    drivers: dict[str, TyreUse]
    order: list[str]
    figure_names: list[str]
    sprint: bool
    event: WeekendEvent
    complete: bool
    session_signatures: dict[str, str]


@dataclass(frozen=True, slots=True)
class TyreSnapshot:
    aggregate: TyreAggregate | None
    fingerprint: str | None


def _session_status(session) -> str:
    status = getattr(session, "session_status", None)
    if status is None:
        status = getattr(session, "session_status_data", None)
    if status is None:
        return ""
    if hasattr(status, "iloc"):
        try:
            status = status.iloc[-1]
        except (IndexError, KeyError):
            return ""
    if hasattr(status, "get"):
        status = status.get("Status", status.get("status", ""))
    return str(status).strip().casefold()


def _session_is_complete(session) -> bool:
    status: pd.DataFrame | None = getattr(session, "session_status", None)
    if status is None:
        status = getattr(session, "session_status_data", None)
    if status is None:
        return False
    try:
        values = list(status["Status"])
    except (KeyError, TypeError, IndexError):
        return _session_status(session) in {"finished", "finalised", "finalized"}
    normalized = [str(value).strip().casefold() for value in values]
    if not normalized:
        return False
    if normalized[-1] in {"finished", "finalised", "finalized"}:
        return True
    if normalized[-1] == "ends":
        non_ends = [value for value in normalized if value != "ends"]
        return bool(non_ends and non_ends[-1] in {"finished", "finalised", "finalized"})
    return False


def _fresh_tyre_stints(session) -> list[tuple[str, pd.DataFrame]]:
    """Collect each driver's explicitly-fresh tyre records.

    Only rows whose ``FreshTyre`` is explicitly True count; missing values
    (pd.merge_asof leaves NaN before a driver's first tyre record) are not
    fresh tyres. Each driver's records are reduced to
    their first record per stint, and drivers without fresh records are
    omitted.
    """
    stints = []
    for driver in session.drivers:
        laps = session.laps.pick_drivers(driver)
        laps = laps[laps["FreshTyre"].eq(True).fillna(False)]
        if laps.empty:
            continue
        abbreviation = session.get_driver(driver).Abbreviation
        stints.append((abbreviation, laps.drop_duplicates(subset=["Stint"], keep="first")))
    return stints


def _loaded_session_signature(session, *, stints: list[tuple[str, pd.DataFrame]] | None = None) -> str:
    if stints is None:
        stints = _fresh_tyre_stints(session)
    records = []
    for abbreviation, laps in stints:
        records.extend((abbreviation, str(lap.Stint), str(lap.Compound)) for lap in laps.itertuples())
    payload = {
        "name": str(session.name),
        "year": int(session.event.year),
        "round": int(session.event.RoundNumber),
        "format": str(session.event.EventFormat),
        "order": list(session.results.Abbreviation),
        "tyres": records,
    }
    if session.name == "Race":
        status: pd.DataFrame | None = getattr(session, "session_status", None)
        payload["status"] = list(status["Status"]) if status is not None else []
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


@tracer.start_as_current_span("weekend.tyre.snapshot")
def collect_tyre_snapshot(current_session: fastf1.core.Session, log: structlog.stdlib.BoundLogger) -> TyreSnapshot:
    """Read the selected event's started sessions for both report reuse and rendering."""
    event = current_session.event
    slots: dict[str, int] = {}
    known_schedule = True
    for slot in range(1, 6):
        name = event.get(f"Session{slot}")
        if pd.isna(name) or name == "":
            continue
        code = session_code(name)
        if code is None or code in slots:
            known_schedule = False
            continue
        slots[code] = slot

    def lookup(code: str) -> fastf1.core.Session | None:
        slot = slots.get(code)
        if slot is None:
            return None
        session = event.get_session(slot)
        if session is None:
            raise ValueError("scheduled session is unavailable")
        return session

    snapshot = _collect_tyres(int(event.year), int(event.RoundNumber), log, current_session, lookup)
    if not known_schedule or session_code(current_session.name) not in slots:
        return TyreSnapshot(snapshot.aggregate, None)
    return snapshot


def _collect_tyres(
    year: int,
    race_number: int,
    log: structlog.stdlib.BoundLogger,
    current_session: fastf1.core.Session | None,
    lookup: Callable[[str], fastf1.core.Session | None],
) -> TyreSnapshot:
    drivers: dict[str, TyreUse] = {}
    order: list[str] = []
    sprint = False
    event_info: WeekendEvent = {"year": year, "round": race_number, "location": ""}
    race_complete = False
    session_signatures: dict[str, str] = {}
    verified = True
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    current_code = None
    if (current_session is not None and int(current_session.event.year) == year
            and int(current_session.event.RoundNumber) == race_number):
        current_code = session_code(current_session.name)
    for session_name in SESSION_TABLE:
        try:
            session = current_session if session_name == current_code else lookup(session_name)
            if session is None:
                continue
            if pd.isna(session.date):
                raise ValueError("scheduled start is missing")
            if now < session.date:
                continue
            reusing_current = session is current_session
            span_name = "weekend.tyre.session_reuse" if reusing_current else "weekend.tyre.session_load"
            with tracer.start_as_current_span(span_name) as span:
                span.set_attribute("session", session_name)
                span.set_attribute("year", year)
                span.set_attribute("round", race_number)
                if not reusing_current:
                    session.load(weather=False, messages=False, telemetry=False)
            with tracer.start_as_current_span("weekend.tyre.session_aggregate") as span:
                span.set_attribute("session", session_name)
                span.set_attribute("year", year)
                span.set_attribute("round", race_number)
                # FastF1 may return from load without lap data. Check the
                # loaded table even when the driver list is empty.
                laps = session.laps
                if isinstance(laps, pd.DataFrame) and not {"FreshTyre", "Stint", "Compound"} <= set(laps.columns):
                    raise ValueError("tyre lap columns are missing")
                stints = _fresh_tyre_stints(session)
                signature = _loaded_session_signature(session, stints=stints)
                session_event: WeekendEvent = {
                    "year": int(session.event.year), "round": int(session.event.RoundNumber),
                    "location": str(session.event.Location),
                }
                session_order = list(session.results.Abbreviation)
                session_sprint = session.event.EventFormat == "sprint_qualifying"
                if session_name == "R":
                    race_complete = _session_is_complete(session)
        except Exception as error:
            verified = False
            log.warning("weekend tyre data unavailable", session=session_name, error=str(error))
            continue
        session_signatures[session_name] = signature
        event_info, order, sprint = session_event, session_order, session_sprint
        for abbreviation, stint_laps in stints:
            data = drivers.setdefault(abbreviation, {"Sessions": [], "Compounds": []})
            data["Sessions"].extend([session_name] * len(stint_laps))
            data["Compounds"].extend(stint_laps["Compound"].tolist())

    figure_names = order + [name for name in drivers if name not in order]
    aggregate = TyreAggregate(
        drivers=drivers, order=order, figure_names=figure_names, sprint=sprint, event=event_info,
        complete=race_complete and verified,
        session_signatures=session_signatures,
    ) if drivers else None
    fingerprint = None
    if verified:
        allocation = constants.compound_counts_sprint if sprint else constants.compound_counts
        payload = (session_signatures, figure_names, allocation, event_info)
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return TyreSnapshot(aggregate, fingerprint)


def make_tyre_figure(aggregate: TyreAggregate):
    drivers = aggregate['drivers']
    order = aggregate['order']
    sprint = aggregate['sprint']
    max_rows = max(len(d['Sessions']) for d in drivers.values())
    names = aggregate['figure_names']
    table_columns = []
    table_colors = []
    for name in names:
        driver_data = drivers.get(name, {'Compounds': [], 'Sessions': []})
        compounds = driver_data['Compounds']
        counts = [f"{compounds.count(compound)}({constants.compound_counts_sprint.get(compound, 0) if sprint else constants.compound_counts.get(compound, 0)})"
                  for compound in constants.compound_color]
        session_list = driver_data['Sessions']
        padding = max_rows - len(session_list)
        table_columns.append(counts + session_list + [""] * padding)
        table_colors.append(list(constants.compound_color.values()) +
                            [constants.compound_color.get(compound, "white") for compound in compounds] +
                            ["white"] * padding)
    with tracer.start_as_current_span("weekend.tyre.figure") as span:
        span.set_attribute("year", aggregate["event"]["year"])
        span.set_attribute("round", aggregate["event"]["round"])
        return go.Figure(data=[go.Table(
            header=go.table.Header(values=names, fill=go.table.header.Fill(color='lightgrey'), align='center'),
            cells=go.table.Cells(values=table_columns, fill=go.table.cells.Fill(color=table_colors), align='center'))])


def save_tyre_figure(
    aggregate: TyreAggregate | None, log: structlog.stdlib.BoundLogger,
    *, output_dir: str | Path | None = None,
) -> None:
    if aggregate is None:
        return
    fig = make_tyre_figure(aggregate)

    event = aggregate['event']
    if output_dir is not None:
        base_dir = Path(output_dir)
    else:
        base_dir = Path("images") / str(event['year']) / f"{event['round']}_{event['location']}"
    save_plotly(fig, base_dir / "tyres.png", log, width=1920, height=1080)
