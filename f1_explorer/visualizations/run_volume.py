from pathlib import Path
from bisect import bisect_left
from typing import cast, TypedDict

from f1_explorer.sessions import is_race_session

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy
import pandas
import plotly.graph_objects as go
import structlog
from fastf1.core import Laps, Session
from plotly.subplots import make_subplots
from opentelemetry import trace

from f1_explorer.scalars import as_int, as_seconds, require_present
from f1_explorer import constants
from f1_explorer.qualifying_periods import QualifyingPeriods, available_periods
from f1_explorer.visualizations.output import resolve_output_dir, save_matplotlib, save_plotly
from f1_explorer.visualizations.race_laptime import race_lap_times
from f1_explorer.visualizations.report import current_report
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key
from f1_explorer.visualizations.style import driver_linestyle, resolve_team_color, plotly_driver_dash

tracer = trace.get_tracer(__name__)

TURBULENCE_GAP_SECONDS = 2.0



class LapStartContext(TypedDict):
    ahead_driver_number: str
    gap: pandas.Timedelta
    within_threshold: bool

def _lap_start_context(laps: Laps, threshold: float = TURBULENCE_GAP_SECONDS) -> dict[tuple[str, int], LapStartContext]:
    """Return the line-crossing context for each lap's start.

    The immediately preceding crossing is used instead of classification
    position, so lapped cars and cars that have changed position are handled
    in on-track order.
    """
    threshold_delta = pandas.to_timedelta(threshold, unit="s")
    events = []
    for row in laps.itertuples():
        if pandas.isna(getattr(row, "Time", pandas.NaT)) or pandas.isna(getattr(row, "DriverNumber", pandas.NA)):
            continue
        events.append((row.Time, str(row.DriverNumber), row))
    events.sort(key=lambda event: event[0])
    event_times = [event[0] for event in events]
    result = {}
    for row in laps.itertuples():
        key = (str(row.DriverNumber), as_int(row.LapNumber)) if not pandas.isna(row.LapNumber) else None
        if key is None or pandas.isna(getattr(row, "LapStartTime", pandas.NaT)):
            continue
        prior_index = bisect_left(event_times, row.LapStartTime) - 1
        if prior_index < 0:
            continue
        crossing_time, ahead_number, _ = events[prior_index]
        if ahead_number == key[0]:
            continue
        lap_start_time: pandas.Timedelta = getattr(row, "LapStartTime")
        gap = lap_start_time - crossing_time
        result[key] = {
            "ahead_driver_number": ahead_number,
            "gap": gap,
            "within_threshold": gap <= threshold_delta,
        }
    return result


def _lap_quality(row) -> tuple[bool, list[str]]:
    """Classify a lap for the R-02 marker outline and explain the result."""
    def is_true(value) -> bool:
        if value is None or value is pandas.NA:
            return False
        present = pandas.notna(value)
        return bool(present) and bool(value)

    reasons = []
    if not is_true(getattr(row, "IsAccurate", False)):
        reasons.append("timing accuracy")
    if is_true(getattr(row, "Deleted", False)):
        reasons.append("deleted")
    if is_true(getattr(row, "FastF1Generated", False)):
        reasons.append("generated timing")
    if not pandas.isna(getattr(row, "PitInTime", pandas.NaT)):
        reasons.append("pit-in lap")
    if not pandas.isna(getattr(row, "PitOutTime", pandas.NaT)):
        reasons.append("pit-out lap")
    status = str(getattr(row, "TrackStatus", ""))
    if status not in {"1", "1.0"}:
        reasons.append(f"track status {status or 'unknown'}")
    return not reasons, reasons


def _interactive_driver_style(session: Session, driver_number, team) -> tuple[str, str]:
    """Return the team color and camera-based Plotly dash for a driver."""
    color = resolve_team_color(team, session)
    dash = plotly_driver_dash(session, driver_number)
    return color, dash


def _race_driver_metadata(drivers: list[tuple[str, str, str | None]]) -> dict[str, list[str | None]]:
    """Keep selection keys aligned with the displayed traces or table columns."""
    return {
        "driverNumbers": [number for number, _, _ in drivers],
        "driverNames": [name for _, name, _ in drivers],
        "driverTeams": [team for _, _, team in drivers],
    }


def _race_team(driver_laps: pandas.DataFrame, team: object = None) -> str | None:
    if pandas.notna(team) and str(team).strip():
        return str(team).strip()
    for value in driver_laps.get("Team", ()):
        if pandas.notna(value) and str(value).strip():
            return str(value).strip()
    return None


def _race_driver_name(number: str, abbreviation: object) -> str:
    return str(abbreviation).strip() if pandas.notna(abbreviation) and str(abbreviation).strip() else f"#{number}"


@tracer.start_as_current_span("plot_lap_number_by_timing")
def plot_lap_number_by_timing(session: Session, log: structlog.stdlib.BoundLogger, *, output_dir: str | Path | None = None):
    """y = ラップ番号
    x = 時間
    Args:
        session: 分析対象のセッション
        log: ロガー
    """
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    try:
        grouped = session.laps.groupby(['Stint', 'DriverNumber'])
        for (stint_num, driver_number), stint_laps in grouped:
            if stint_laps.empty:
                continue
            team = stint_laps.Team.iloc[0]
            color = resolve_team_color(team, session, empty_color="white")
            stint_laps = stint_laps.sort_values(by='LapNumber')
            lap_numbers = stint_laps.LapNumber
            lap_starts = stint_laps.LapStartDate
            if stint_num == 1:
                ax.plot(lap_starts, lap_numbers, color=color,
                        linestyle=driver_linestyle(session.event.year, int(cast(str, driver_number))),
                        label=stint_laps.Driver.iloc[0])
            else:
                ax.plot(lap_starts, lap_numbers, color=color,
                        linestyle=driver_linestyle(session.event.year, int(cast(str, driver_number))))
        ax.legend(fontsize='small')
        ax.grid(True)
        output_path = resolve_output_dir(session, output_dir) / "lap_number_by_timing.png"
        save_matplotlib(fig, output_path, log)
    finally:
        plt.close(fig)


@tracer.start_as_current_span("plot_laptime")
def plot_laptime(
        session: Session,
        log: structlog.stdlib.BoundLogger,
        *,
        output_dir: str | Path | None = None,
        exclude_pit_laps: bool = False,
        periods: QualifyingPeriods | None = None,
):
    """ラップごとのタイムの一覧を作成する
    Args:
        session: セッション
        log: ロガー
        exclude_pit_laps: ピットイン・ピットアウトを含むラップを除外する
        periods: 予選区分。指定時は区分別の表を作り、区分がなければ予選全体の表にする
    """
    sections = available_periods(periods) if periods is not None else []
    if sections:
        _save_laptime_sections(session, log, sections, output_dir, exclude_pit_laps=exclude_pit_laps)
        return

    table, heights, drivers = _make_laptime_table(
        session,
        session.laps,
        "Qualifying" if periods is not None else "Lap",
        exclude_pit_laps=exclude_pit_laps,
    )
    fig = go.Figure(
        data=[table],
        layout=go.Layout(autosize=True, margin=go.layout.Margin(l=10, r=10, t=20, b=20, autoexpand=True)),
    )
    if _is_race_session(session):
        fig.update_layout(meta={"f1ExplorerKind": "raceLapTimeTable", **_race_driver_metadata(drivers)})
    image_height = max(1200, sum(heights) + 80)
    save_plotly(fig, resolve_output_dir(session, output_dir) / "laptime_table.png", log,
                width=1920, height=image_height)


def _observed_interval(start, end) -> str:
    if pandas.isna(start) or pandas.isna(end) or end < start:
        return "—"
    return f"{(end - start).total_seconds():.3f}"


def _pit_lap_cell_text(official: str, first: str, second: str, suffix: str = "") -> str:
    """Render the shared lap-time / two-interval HTML cell skeleton."""
    return f"{official}<br>({first}<br>{second}){suffix}"


def _race_pit_lap_cell(lap, next_lap) -> str:
    end = lap.get("Time", pandas.NaT)
    if (next_lap is not None and pandas.notna(lap.LapNumber)
            and pandas.notna(next_lap.LapNumber) and next_lap.LapNumber == lap.LapNumber + 1
            and pandas.notna(next_lap.LapStartTime)):
        end = next_lap.LapStartTime

    official = "—" if pandas.isna(lap.LapTime) else str(lap.LapTime.total_seconds())
    if pandas.isna(lap.PitInTime):
        first = _observed_interval(lap.LapStartTime, lap.PitOutTime)
        second = _observed_interval(lap.PitOutTime, end)
    elif pandas.isna(lap.PitOutTime):
        first = _observed_interval(lap.PitInTime, end)
        second = _observed_interval(lap.LapStartTime, lap.PitInTime)
    else:
        first = _observed_interval(lap.PitInTime, end)
        second = "/" + _observed_interval(lap.LapStartTime, lap.PitOutTime)
    return _pit_lap_cell_text(official, first, second)


def _make_laptime_table(
        session: Session,
        laps: pandas.DataFrame,
        section_label: str,
        *,
        exclude_pit_laps: bool = False,
) -> tuple[go.Table, list[int], list[tuple[str, str, str | None]]]:
    if exclude_pit_laps:
        laps = _laps_without_pit_laps(laps)

    race = _is_race_session(session)
    present_drivers = {str(driver_number) for driver_number in laps.DriverNumber.unique()}
    driver_numbers = [driver_number for driver_number in session.drivers if str(driver_number) in present_drivers]
    header = ["Lap" if race else f"{section_label} Lap"]
    drivers = []
    max_laps = max((
        len(laps[laps.DriverNumber.astype(str) == str(driver_number)])
        for driver_number in driver_numbers
    ), default=0)
    lap_numbers = [str(i) for i in range(1, max_laps + 1)]
    cells: list[list[str]] = [lap_numbers]
    colors = [["#f0f0f0"] * max_laps]

    for driver_number in driver_numbers:
        driver_laps = laps[laps.DriverNumber.astype(str) == str(driver_number)].sort_values(by='LapNumber')
        driver = session.get_driver(driver_number)
        abbreviation = driver.Abbreviation
        if race:
            abbreviation = _race_driver_name(str(driver_number), abbreviation)
            team = _race_team(driver_laps, getattr(driver, "TeamName", None))
            drivers.append((str(driver_number), abbreviation, team))
        header.append(abbreviation)
        values = []
        lap_colors = []
        for row_index in range(len(driver_laps)):
            lap = driver_laps.iloc[row_index]
            lap_colors.append(constants.compound_color.get(lap.Compound, "#dddddd"))
            stint_label = ""
            if exclude_pit_laps:
                stint_number = int(lap.Stint) if pandas.notna(lap.Stint) else "?"
                stint_label = f"<br>(S{stint_number})"
            if race and (pandas.notna(lap.PitInTime) or pandas.notna(lap.PitOutTime)):
                next_lap = driver_laps.iloc[row_index + 1] if row_index + 1 < len(driver_laps) else None
                values.append(_race_pit_lap_cell(lap, next_lap))
                continue
            if pandas.isna(lap.LapTime):
                values.append("")
                continue
            if pandas.isna(lap.PitInTime) and pandas.isna(lap.PitOutTime):
                values.append(str(lap.LapTime.total_seconds()) + stint_label)
            elif pandas.isna(lap.PitOutTime):
                pit_in = lap.LapStartTime.total_seconds() + lap.LapTime.total_seconds() - lap.PitInTime.total_seconds()
                values.append(_pit_lap_cell_text(
                    str(lap.LapTime.total_seconds()), f"{pit_in:.3f}",
                    f"{lap.LapTime.total_seconds() - pit_in:.3f}", stint_label))
            elif pandas.isna(lap.PitInTime):
                pit_out = lap.PitOutTime.total_seconds() - lap.LapStartTime.total_seconds()
                values.append(_pit_lap_cell_text(
                    str(lap.LapTime.total_seconds()), f"{pit_out:.3f}",
                    f"{lap.LapTime.total_seconds() - pit_out:.3f}", stint_label))
            else:
                pit_in = lap.LapStartTime.total_seconds() + lap.LapTime.total_seconds() - lap.PitInTime.total_seconds()
                pit_out = lap.PitOutTime.total_seconds() - lap.LapStartTime.total_seconds()
                values.append(_pit_lap_cell_text(
                    str(lap.LapTime.total_seconds()), f"{pit_in:.3f}",
                    f"/{pit_out:.3f}", stint_label))
        cells.append(values)
        colors.append(lap_colors)

    for i in range(len(cells)):
        if len(cells[i]) < max_laps:
            cells[i].extend([""] * (max_laps - len(cells[i])))
        if len(colors[i]) < max_laps:
            colors[i].extend(["#f0f0f0"] * (max_laps - len(colors[i])))

    heights = [26] * max_laps
    for rows in cells:
        for i, row in enumerate(rows):
            if '<br>' in row:
                heights[i] = 65

    return go.Table(
        header=go.table.Header(values=header, fill=go.table.header.Fill(color='lightgrey'), align='center'),
        cells=go.table.Cells(values=cells, fill=go.table.cells.Fill(color=colors), align='center'),
    ), heights, drivers


def _laps_without_pit_laps(laps: pandas.DataFrame) -> pandas.DataFrame:
    """Return the timed laps shown in qualifying lap-time charts."""

    return laps[laps.PitOutTime.isna() & laps.PitInTime.isna()]


def _minimum_lap_seconds(laps: pandas.DataFrame) -> float | None:
    """Return the fastest timed lap in seconds, or None when no timed lap exists."""

    minimum = laps.LapTime.dt.total_seconds().min()
    return float(minimum) if pandas.notna(minimum) else None


def _lap_start_dates(session: Session, laps: pandas.DataFrame) -> pandas.Series:
    """Return absolute lap-start timestamps, filling from session time when needed."""

    starts = pandas.to_datetime(laps["LapStartDate"], errors="coerce")
    session_start: pandas.Timestamp | None = getattr(session, "t0_date", None)
    if session_start is None or pandas.isna(session_start):
        return starts
    session_start = pandas.Timestamp(require_present(session_start))
    if pandas.notna(session_start):
        fallback = pandas.Timestamp(session_start) + laps["LapStartTime"]
        starts = starts.fillna(fallback)
    return starts


def _save_laptime_sections(session: Session, log: structlog.stdlib.BoundLogger, sections: list[tuple[str, Laps]],
                            output_dir: str | Path | None, *, exclude_pit_laps: bool) -> None:
    prepared = [
        _make_laptime_table(session, laps, label, exclude_pit_laps=exclude_pit_laps)
        for label, laps in sections
    ]
    row_heights = [max(320, sum(heights) + 100) for _, heights, _ in prepared]
    fig = make_subplots(
        rows=len(sections), cols=1,
        specs=[[{"type": "table"}] for _ in sections],
        subplot_titles=[label for label, _ in sections],
        row_heights=row_heights,
        vertical_spacing=0.04,
    )
    for row, (table, _, _) in enumerate(prepared, start=1):
        fig.add_trace(table, row=row, col=1)
    fig.update_layout(autosize=True, margin=go.layout.Margin(l=10, r=10, t=40, b=20, autoexpand=True))
    save_plotly(fig, resolve_output_dir(session, output_dir) / "laptime_table.png", log,
                width=1920, height=max(1200, sum(row_heights)))


@tracer.start_as_current_span("plot_pit_time")
def plot_pit_time(session: Session, log: structlog.stdlib.BoundLogger, *, output_dir: str | Path | None = None):
    """pitのタイムの一覧を作成する
    Args:
        session: セッション
        log: ロガー
    """
    header = [""]
    data_rows = [["No<br>pit<br>in<br>out<br>in<br>out<br>sum"]]
    pits = []

    def lap_seconds_text(value: object) -> str:
        return "—" if pandas.isna(value) else f"{as_seconds(value):.3f}"

    for n in session.drivers:
        driver_laps = session.laps.pick_drivers(n)
        if driver_laps is None:
            continue
        driver_laps = driver_laps.sort_values(by='LapNumber')
        lap_times = []
        for i in range(len(driver_laps)):
            outLap = driver_laps.iloc[i]
            if pandas.isna(outLap.PitOutTime):
                continue
            j = i - 1
            if j < 0:
                continue
            inLap = driver_laps.iloc[j]
            if (pandas.isna(inLap.LapNumber) or pandas.isna(outLap.LapNumber)
                    or outLap.LapNumber != inLap.LapNumber + 1
                    or pandas.isna(inLap.PitInTime) or pandas.isna(outLap.LapStartTime)
                    or not inLap.PitInTime <= outLap.LapStartTime <= outLap.PitOutTime):
                log.warning("Skipping unmatched or invalid pit timing", driver=n,
                            lap_number=outLap.LapNumber)
                continue
            pitInTime = (outLap.LapStartTime - inLap.PitInTime).total_seconds()
            pitOutTime = (outLap.PitOutTime - outLap.LapStartTime).total_seconds()
            pit = pitInTime + pitOutTime
            lap_sum = ("—" if pandas.isna(inLap.LapTime) or pandas.isna(outLap.LapTime)
                       else str(as_seconds(inLap.LapTime + outLap.LapTime)))
            lap_times.append(
                f"{outLap.LapNumber}"
                f"<br>{"{:.3f}".format(pit)}"
                f"<br>{"{:.3f}".format(pitInTime)}"
                f"<br>{"{:.3f}".format(pitOutTime)}"
                f"<br>{lap_seconds_text(inLap.LapTime)}"
                f"<br>{lap_seconds_text(outLap.LapTime)}"
                f"<br>{lap_sum}"
            )
            pits.append(pit)
        if not lap_times:
            continue
        header.append(session.get_driver(n).Abbreviation)
        data_rows.append(lap_times)

    header.append('avg')
    statistics = ([f"{value:.3f}" for value in (numpy.mean(pits), min(pits), max(pits))]
                  if pits else ["—", "—", "—"])
    data_rows.append(["<br>".join([str(len(pits)), *statistics])])

    fig = go.Figure(
        data=[go.Table(
            header=go.table.Header(
                values=header, fill=go.table.header.Fill(color='lightgrey'), align='center'),
            cells=go.table.Cells(values=data_rows, align='center'))],
        layout=go.Layout(autosize=True, margin=go.layout.Margin(autoexpand=True)))

    output_path = resolve_output_dir(session, output_dir) / "pittime_table.png"
    save_plotly(fig, output_path, log, width=1920, height=2160)


@tracer.start_as_current_span("plot_laptime_by_lap_number")
def plot_laptime_by_lap_number(session: Session, log: structlog.stdlib.BoundLogger, *, output_dir: str | Path | None = None):
    """
    y = ラップタイム
    x = ラップ番号
    Args:
        session: 分析対象のセッション
        log: ロガー
    """
    minimum = _minimum_lap_seconds(session.laps)
    if minimum is None:
        log.info("Skipping plot_laptime_by_lap_number: no finite lap time")
        return
    output_path = resolve_output_dir(session, output_dir) / "laptime_by_lap_number.png"
    report = current_report()
    if report is not None:
        report.register_plotly(_make_interactive_laptime_by_lap_number(session), output_path)
        return

    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    try:
        grouped = session.laps.groupby(['DriverNumber'])
        for _, stint_laps in grouped:
            if stint_laps.empty:
                continue
            team = stint_laps.Team.iloc[0]
            color = resolve_team_color(team, session, empty_color="white")
            stint_laps = stint_laps.sort_values(by='LapNumber')
            lap_times = stint_laps.LapTime.dt.total_seconds().tolist()
            lap_numbers = stint_laps.LapNumber
            ax.plot(lap_numbers, lap_times, color=color,
                    linestyle=driver_linestyle(session.event.year, int(stint_laps.DriverNumber.iloc[0])),
                    label=stint_laps.Driver.iloc[0])
        ax.set_ylim(top=minimum, bottom=minimum * 1.25)
        ax.legend(fontsize='small')
        ax.grid(True)
        save_matplotlib(fig, output_path, log)
    finally:
        plt.close(fig)



def _is_race_session(session: Session) -> bool:
    """Return whether the session is a race, including a sprint race."""

    return is_race_session(getattr(session, "name", ""))


def _interactive_race_laptime_range(session: Session) -> list[float] | None:
    """Calculate the narrower of the race graph and fixed fastest-lap ranges."""

    if not _is_race_session(session):
        return None
    times = race_lap_times(session.laps)
    if times is None:
        return None
    graph_range = list(times.axis_range)
    if graph_range[0] - graph_range[1] >= 15:
        return [times.fastest + 14.5, times.fastest - 0.5]
    return graph_range


def _make_interactive_laptime_by_lap_number(session: Session) -> go.Figure:
    """Build the interactive lap-number chart for the report."""
    fig = go.Figure()
    ranks = driver_order(session)
    lap_context = _lap_start_context(session.laps)
    groups = sorted(session.laps.groupby("DriverNumber"), key=lambda item: driver_sort_key(item[0], ranks))
    race = _is_race_session(session)
    drivers = []
    for driver_number, driver_laps in groups:
        all_laps = driver_laps.sort_values("LapNumber")
        driver_laps = all_laps.dropna(subset=["LapTime"])
        if driver_laps.empty:
            continue
        abbreviation = driver_laps.Driver.iloc[0]
        driver = _race_driver_name(str(driver_number), abbreviation) if race else str(abbreviation)
        if race:
            team = _race_team(all_laps)
            drivers.append((str(driver_number), driver, team))
        else:
            team = driver_laps.Team.iloc[0] if "Team" in driver_laps else ""
        color, dash = _interactive_driver_style(session, driver_number, team)
        marker_colors, marker_line_colors, marker_line_widths, customdata = [], [], [], []
        for row in driver_laps.itertuples():
            context = lap_context.get((str(driver_number), as_int(row.LapNumber)))
            clean, reasons = _lap_quality(row)
            close = context is not None and bool(context["within_threshold"])
            marker_colors.append("white" if close else color)
            marker_line_colors.append(color if clean else "black")
            marker_line_widths.append(1.5 if clean else 1.0)
            gap_text = "unknown" if context is None else f'{context["gap"].total_seconds():.3f}s'
            ahead_text = "unknown" if context is None else str(context["ahead_driver_number"])
            quality_text = "clean" if clean else "non-clean: " + ", ".join(reasons)
            customdata.append([str(row.Compound), row.TyreLife, row.Stint, ahead_text, gap_text, quality_text])
        fig.add_trace(go.Scatter(
            x=driver_laps.LapNumber.tolist(),
            y=driver_laps.LapTime.dt.total_seconds().tolist(),
            mode="lines+markers",
            name=driver,
            line={"color": color, "dash": dash},
            marker={"color": marker_colors, "line": {"color": marker_line_colors, "width": marker_line_widths}},
            legendrank=ranks.get(str(driver_number), 1_000_000),
            customdata=customdata,
            hovertemplate=(
                "Driver: %{fullData.name}<br>Lap: %{x}<br>Time: %{y:.3f}s"
                "<br>Compound: %{customdata[0]}<br>Tyre life: %{customdata[1]}"
                "<br>Stint: %{customdata[2]}<br>Ahead at lap start: %{customdata[3]}"
                "<br>Gap at lap start: %{customdata[4]}<br>Lap quality: %{customdata[5]}<extra></extra>"
            ),
        ))
    y_range = _interactive_race_laptime_range(session)
    yaxis = go.layout.YAxis(title="Lap Time [s]")
    if y_range is None:
        yaxis["autorange"] = "reversed"
    else:
        yaxis.update(autorange=False, range=y_range)
    meta = {"f1ExplorerKind": "raceLapTime", "f1ExplorerDisplayRules": True}
    if race:
        meta.update(_race_driver_metadata(drivers))
        fig.update_layout(showlegend=True)
    fig.update_layout(
        title="Lap Time by Lap Number (interactive)",
        xaxis_title="Lap Number",
        yaxis=yaxis,
        xaxis=dict(rangeslider=dict(visible=True)),
        hovermode="closest",
        legend_title="Driver (click to toggle)",
        meta=meta,
        margin=dict(l=60, r=20, t=60, b=50),
    )
    return fig


@tracer.start_as_current_span("plot_laptime_by_timing")
def plot_laptime_by_timing(
        session: Session,
        log: structlog.stdlib.BoundLogger,
        *,
        output_dir: str | Path | None = None,
        exclude_pit_laps: bool = False,
        periods: QualifyingPeriods | None = None,
):
    """
    y = ラップタイム
    x = 時間
    Args:
        session: 分析対象のセッション
        log: ロガー
        exclude_pit_laps: ピットイン・ピットアウトを含むラップを除外する
        periods: 予選区分。指定時は取得できた区分の周回だけを表示する
    """
    laps = session.laps
    if periods is not None:
        # Sections are slices of session.laps, so their row labels select the source rows.
        indices = [index for _, part in available_periods(periods) for index in part.index]
        if indices:
            laps = laps.loc[indices]
    if exclude_pit_laps:
        laps = _laps_without_pit_laps(laps)
    minimum = _minimum_lap_seconds(laps)
    if minimum is None:
        log.info("Skipping plot_laptime_by_timing: no finite lap time")
        return
    output_path = resolve_output_dir(session, output_dir) / "laptime_by_timing.png"
    report = current_report()
    if report is not None:
        report.register_plotly(_make_interactive_laptime_by_timing(session, laps), output_path)
        return

    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    try:
        grouped = laps.groupby(['DriverNumber'])
        for _, driver_laps in grouped:
            if driver_laps.empty:
                continue
            team = driver_laps.Team.iloc[0]
            color = resolve_team_color(team, session, empty_color="white")
            driver_laps = driver_laps.sort_values(by='LapNumber').copy()
            driver_laps['_LapStartDate'] = _lap_start_dates(session, driver_laps)
            show_label = True
            for _, stint_laps in driver_laps.groupby('Stint', sort=False, dropna=False):
                lap_times = stint_laps.LapTime.dt.total_seconds().tolist()
                lap_starts = stint_laps['_LapStartDate'].values
                if not lap_times or len(lap_starts) == 0:
                    continue
                ax.plot(
                    lap_starts,
                    lap_times,
                    color=color,
                    linestyle=driver_linestyle(session.event.year, int(stint_laps.DriverNumber.iloc[0])),
                    label=stint_laps.Driver.iloc[0] if show_label else None,
                )
                show_label = False
        ax.set_ylim(top=minimum, bottom=minimum * 1.25)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
        ax.legend(fontsize='small')
        ax.grid(True)
        save_matplotlib(fig, output_path, log)
    finally:
        plt.close(fig)



def _make_interactive_laptime_by_timing(session: Session, laps: pandas.DataFrame | None = None) -> go.Figure:
    """Build the interactive time-axis lap-time chart for the report."""
    if laps is None:
        laps = session.laps
    fig = go.Figure()
    ranks = driver_order(session)
    groups = sorted(laps.groupby("DriverNumber"), key=lambda item: driver_sort_key(item[0], ranks))
    for driver_number, driver_laps in groups:
        driver_laps = driver_laps.sort_values("LapNumber").dropna(subset=["LapTime"])
        if driver_laps.empty:
            continue
        starts = _lap_start_dates(session, driver_laps).tolist()
        driver = str(driver_laps.Driver.iloc[0])
        team = driver_laps.Team.iloc[0] if "Team" in driver_laps else ""
        color, dash = _interactive_driver_style(session, driver_number, team)
        x = []
        y = []
        customdata = []
        previous_stint = object()
        for lap_start, row in zip(starts, driver_laps.itertuples()):
            stint = None if pandas.isna(row.Stint) else row.Stint
            if x and stint != previous_stint:
                x.append(None)
                y.append(None)
                customdata.append([None, None, None, None])
            x.append(lap_start)
            y.append(as_seconds(row.LapTime))
            customdata.append([as_int(row.LapNumber), str(row.Compound), row.TyreLife, row.Stint])
            previous_stint = stint
        fig.add_trace(go.Scatter(
            x=x,
            y=y,
            mode="lines+markers",
            name=driver,
            line={"color": color, "dash": dash},
            legendrank=ranks.get(str(driver_number), 1_000_000),
            customdata=customdata,
            hovertemplate=(
                "Driver: %{fullData.name}<br>Start: %{x|%H:%M}<br>Time: %{y:.3f}s"
                "<br>Lap: %{customdata[0]}<br>Compound: %{customdata[1]}"
                "<br>Tyre life: %{customdata[2]}<br>Stint: %{customdata[3]}<extra></extra>"
            ),
        ))
    fig.update_layout(
        title="Lap Time by Session Time (interactive)",
        xaxis_title="Time",
        yaxis_title="Lap Time [s]",
        yaxis_autorange="reversed",
        xaxis=dict(tickformat="%H:%M", rangeslider=dict(visible=True)),
        hovermode="closest",
        legend_title="Driver (click to toggle)",
        margin=dict(l=60, r=20, t=60, b=50),
    )
    return fig
