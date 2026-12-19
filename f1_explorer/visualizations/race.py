import datetime
import os
from collections.abc import Iterable
from pathlib import Path
from math import isfinite
from typing import cast

from f1_explorer.circuit import circuit_info_or_none

import matplotlib as mpl
import matplotlib.pyplot as plt
import pandas
import plotly.graph_objects as go
from fastf1.core import Session, Laps
from opentelemetry import trace

from f1_explorer.scalars import as_float
from f1_explorer import constants
from f1_explorer import util
from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.driver_laps import DriverLaps
from f1_explorer.visualizations.domain.lap import Lap
from f1_explorer.visualizations.domain.tyre import Tyre
from f1_explorer.visualizations.output import WarningLoggerLike, save_matplotlib, save_plotly
from f1_explorer.visualizations.report import current_report
from f1_explorer.visualizations.race_laptime import race_lap_times
from f1_explorer.visualizations.race_metrics import (
    GapObservation,
    GapObservationsByDriver,
    gap_observations_all,
    inclusive_lap_span,
)
from f1_explorer.visualizations.session_order import driver_order, driver_sort_key
from f1_explorer.visualizations.style import driver_linestyle, resolve_team_color, plotly_driver_dash
from f1_explorer.visualizations.race_start import start_samples

tracer = trace.get_tracer(__name__)


@tracer.start_as_current_span("execute")
def execute(session: Session, log: WarningLoggerLike, images_path: str, logs_path: str, lap_time_range: int | None,
            gap_top_range: int | None,
            gap_ahead_range: int | None):
    driver_laps_set = make_driver_laps_set(session.laps)
    laptime(log, images_path, "laptime_graph", session, lap_time_range, driver_laps_set)
    gaps_ahead = gap_observations_all(driver_laps_set, ahead=True)
    gaps_top = gap_observations_all(driver_laps_set, ahead=False)
    gap_to_ahead_table(log, f"{images_path}/gap_ahead_table.png", driver_laps_set,
                       ranks=driver_order(session), observations=gaps_ahead)
    gap_to_top_table(log, f"{images_path}/gap_top_table.png", driver_laps_set, session,
                     observations=gaps_top)
    gap_to_ahead_graph(log, images_path, "gap_ahead_graph", session, gap_ahead_range, driver_laps_set,
                       observations=gaps_ahead)
    gap_to_top_graph(log, images_path, "gap_top_graph", session, gap_top_range, driver_laps_set,
                     observations=gaps_top)
    positions(log, f"{images_path}/position.png", session, driver_laps_set)
    speed_first_10s(log, f"{images_path}/speed_first_10s.png", session)
    speed_until_turn1(log, f"{images_path}/speed_until_turn1.png", session)
    tyres(log, f"{images_path}/tyres.png", session.laps)
    write_messages(session, logs_path)
    write_track_status(session, logs_path)
    Path(logs_path).mkdir(parents=True, exist_ok=True)
    Path(f"{logs_path}/timestamp.txt").write_text(
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8"
    )


def make_driver_laps_set(laps: Laps) -> list[DriverLaps]:
    """Convert session laps into the small analysis-oriented domain model.

    A record with a valid lap number is kept even when its lap time,
    session-elapsed time, or position is missing; the missing value is
    stored as ``None`` so each chart can decide whether that lap is
    usable.  Times are session elapsed times (FastF1 ``Laps.Time``).
    Present values are never coerced into zero or fabricated times.
    """
    result = []
    grouped = laps.groupby(['DriverNumber'])
    for _, stint_laps in grouped:
        first_lap = stint_laps.iloc[0]
        driver = Driver(int(first_lap.DriverNumber), first_lap.Driver, first_lap.Team)
        lap_map: dict[int, Lap] = {}
        for _, lap_row in cast(Laps, stint_laps).iterlaps():
            lap_number = _positive_integer(lap_row.LapNumber)
            if lap_number is None:
                continue
            lap = Lap(
                None if pandas.isna(lap_row.LapTime) else float(lap_row.LapTime.total_seconds()),
                None if pandas.isna(lap_row.Time) else lap_row.Time,
                _positive_integer(lap_row.Position),
                not pandas.isna(lap_row.PitOutTime),
                Tyre(lap_row.Compound, lap_row.FreshTyre),
            )
            lap_map[lap_number] = lap
        if lap_map:
            result.append(DriverLaps(driver, lap_map))
    return sorted(result, key=lambda item: item.driver.number)


def _positive_integer(value: object) -> int | None:
    """Accept integral lap numbers and ranks without truncating fractional values."""
    if isinstance(value, bool):
        return None
    try:
        number = as_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if number > 0 and number.is_integer() else None


@tracer.start_as_current_span("laptime")
def laptime(log: WarningLoggerLike, filepath: str, filename: str, session: Session, r: int | None, lap_logs: list[DriverLaps]):
    """Plot each driver's complete lap times against lap number.

    Laps without a time, session elapsed time, or position are omitted.
    ``r`` selects the y-axis range and ``lap_logs`` supplies driver records.
    """
    times = race_lap_times(session.laps)
    if times is None:
        log.info("Skipping laptime_graph: no recorded lap time")
        return
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    try:
        for lap_log in lap_logs:
            complete = [
                (number, lap) for number, lap in sorted(lap_log.get_laps().items())
                if lap.get_time() is not None and lap.get_at() is not None and lap.get_position() is not None
            ]
            if not complete:
                continue
            lap_numbers = [number for number, _ in complete]
            lap_times = [lap.get_time() for _, lap in complete]
            color = resolve_team_color(lap_log.get_driver().get_team_name(), session)
            ax.plot(lap_numbers, lap_times, color=color, label=lap_log.get_driver().get_name(), linewidth=0.5,
                    linestyle=driver_linestyle(session.event.year, lap_log.get_driver().get_number()))
        if ax.get_legend_handles_labels()[0]:
            ax.legend(fontsize='small')
        ax.set_ylim(*times.axis_range)
        ax.set_xlabel("Lap Number [lap]")
        ax.set_ylabel("Lap Time [s]")
        ax.grid(True)
        output_path = f"{filepath}/{filename}.png"
        if current_report() is not None:
            save_matplotlib(fig, output_path, log)
            return
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        fig.savefig(output_path, bbox_inches='tight')
        log.info(f"Saved plot to {output_path}")
        if r is not None:
            ax.set_ylim(top=times.fastest, bottom=times.fastest + r)
            ax.grid(True)
            output_path = f"{filepath}/{filename}_{r}.png"
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            fig.savefig(output_path, bbox_inches='tight')
            log.info(f"Saved plot to {output_path}")
    finally:
        plt.close(fig)


def result_ranked(lap_logs: list[DriverLaps], ranks: dict[str, int]) -> list[DriverLaps]:
    """ラップ群を公式結果順位順（未順位は車番文字列順）に並べ替える。"""
    return sorted(
        lap_logs,
        key=lambda item: driver_sort_key(item.get_driver().get_number(), ranks),
    )


def _resolved_observations(observations: GapObservationsByDriver | None,
                           sorted_lap_logs: list[DriverLaps], *, ahead: bool) -> GapObservationsByDriver:
    """Return supplied gap observations, computing them for one direction if absent.

    A supplied mapping must cover every driver in ``sorted_lap_logs`` and be
    derived from the same comparison direction.
    """
    if observations is not None:
        return observations
    return gap_observations_all(sorted_lap_logs, ahead=ahead)


def _gap_evidence_meta(sorted_lap_logs: list[DriverLaps],
                       observations_by_driver: GapObservationsByDriver) -> dict[str, list[dict[str, object]]]:
    """Build the ``gapEvidence`` layout meta shared by the gap tables."""
    return {"gapEvidence": [
        {"driver": str(driver.get_driver().get_number()), "lap": item.lap_number,
         "comparison": item.comparison_number, "reason": item.reason or "valid"}
        for driver in sorted_lap_logs
        for item in observations_by_driver[driver.get_driver().get_number()]
    ]}


@tracer.start_as_current_span("gap_to_ahead_table")
def gap_to_ahead_table(log: WarningLoggerLike, filepath: str, lap_logs: list[DriverLaps], *,
                       ranks: dict[str, int] = {},
                       observations: GapObservationsByDriver | None = None):
    """ラップごとのギャップの一覧を作成する
    Args:
        log: ロガー
        filepath: 画像を保存する先のpathとファイル名
        lap_logs: ドライバーごとのラップ
        ranks: 車番ごとの表示順位。空の場合は車番文字列順。
        observations: 計算済みの車番ごとの前順位差。None の場合は内部で計算する。
    """
    header = ["Lap"]
    all_gaps = []
    fill_colors = []
    max_lap_number = max((max(dl.get_laps()) for dl in lap_logs if dl.get_laps()), default=0)
    sorted_lap_logs = result_ranked(lap_logs, ranks)
    observations = _resolved_observations(observations, sorted_lap_logs, ahead=True)
    for driver_laps in sorted_lap_logs:
        gap_by_lap = {item.lap_number: item.seconds for item in observations[driver_laps.get_driver().get_number()]}
        gaps = []
        colors = []
        for i in range(1, max_lap_number + 1):
            diff = gap_by_lap.get(i)
            gaps.append('---' if diff is None else diff)
            if diff is None:
                colors.append('#ffffff')
                continue
            if diff < 3:
                colors.append('#9966ff')
            elif diff > 20:
                colors.append('#e95464')
            else:
                colors.append('#ffffff')
        header.append(driver_laps.get_driver().get_name())
        all_gaps.append(gaps)
        fill_colors.append(colors)
    fig = go.Figure(
        data=[go.Table(
            header=go.table.Header(
                values=header, fill=go.table.header.Fill(color='lightgrey'), align='center'),
            cells=go.table.Cells(
                values=[list(range(1, max_lap_number + 1))] + all_gaps,
                fill=go.table.cells.Fill(color=[["#f0f0f0"] * max_lap_number] + fill_colors),
                align='center'))],
        layout=go.Layout(autosize=True, margin=go.layout.Margin(autoexpand=True)))

    fig.update_layout(meta=_gap_evidence_meta(sorted_lap_logs, observations))
    save_plotly(fig, filepath, log, width=1920, height=1620)


@tracer.start_as_current_span("gap_to_top_table")
def gap_to_top_table(log: WarningLoggerLike, filepath: str, lap_logs: list[DriverLaps], session: Session, *,
                     observations: GapObservationsByDriver | None = None):
    """ラップごとのTopへのギャップの一覧を作成する
    Args:
        log: ロガー
        filepath: 画像を保存する先のpathとファイル名
        lap_logs: ドライバーごとのラップ
        session: Session
        observations: 計算済みの車番ごとの首位差。None の場合は内部で計算する。
    """
    header = ["Lap"]
    all_gaps = []
    fill_colors = []
    max_lap_number = max((max(dl.get_laps()) for dl in lap_logs if dl.get_laps()), default=0)
    ranks = driver_order(session)
    sorted_lap_logs = result_ranked(lap_logs, ranks)
    observations = _resolved_observations(observations, sorted_lap_logs, ahead=False)
    for driver_laps in sorted_lap_logs:
        gap_by_lap = {item.lap_number: item.seconds for item in observations[driver_laps.get_driver().get_number()]}
        gaps = []
        colors = []
        for i in range(1, max_lap_number + 1):
            diff = gap_by_lap.get(i)
            if diff is None:
                gaps.append('---')
                colors.append('#ffffff')
                continue
            gaps.append(diff)
            if diff == 0 and driver_laps.get_laps().get(i) is not None and driver_laps.get_laps()[i].get_position() == 1:
                colors.append('gold')
                continue
            if diff < 5:
                colors.append('#9966ff')
            elif diff < 30:
                colors.append('#e95464')
            else:
                colors.append('#ffffff')
        header.append(driver_laps.get_driver().get_name())
        all_gaps.append(gaps)
        fill_colors.append(colors)
    fig = go.Figure(
        data=[go.Table(
            header=go.table.Header(
                values=header, fill=go.table.header.Fill(color='lightgrey'), align='center'),
            cells=go.table.Cells(
                values=[list(range(1, max_lap_number + 1))] + all_gaps,
                fill=go.table.cells.Fill(
                    color=[["#f0f0f0"] * max_lap_number] + fill_colors), align='center'))],
        layout=go.Layout(autosize=True, margin=go.layout.Margin(autoexpand=True)))

    fig.update_layout(meta=_gap_evidence_meta(sorted_lap_logs, observations))
    save_plotly(fig, filepath, log, width=1920, height=1620)


def _gap_trace(fig: go.Figure, session: Session, driver_laps: DriverLaps,
               observations: list[GapObservation]) -> list[float]:
    """Add one driver's gap series and return its finite gap values."""
    driver = driver_laps.get_driver()
    fig.add_trace(go.Scatter(
        x=[item.lap_number for item in observations],
        y=[item.seconds for item in observations],
        mode="lines",
        name=driver.get_name(),
        line={
            "color": resolve_team_color(driver.get_team_name(), session),
            "dash": plotly_driver_dash(session, driver.get_number()),
            "width": 1.5,
        },
        customdata=[[item.comparison_number, item.reason or "valid"] for item in observations],
        hovertemplate="Lap %{x}<br>Same-lap gap %{y:.3f} s<br>Comparison car: %{customdata[0]}<br>Status: %{customdata[1]}<extra>%{fullData.name}</extra>",
    ))
    return [item.seconds for item in observations
            if item.seconds is not None and isfinite(item.seconds)]


@tracer.start_as_current_span("gap_to_ahead")
def gap_to_ahead_graph(log: WarningLoggerLike, filepath: str, filename: str, session: Session, r: int | None,
                       lap_logs: list[DriverLaps], *,
                       observations: GapObservationsByDriver | None = None):
    """x = ラップ番号, y = 前走とのギャップのドライバーごとの推移
    Args:
        log: ロガー
        filepath: 画像を保存する先のpath
        filename: 画像名
        session: セッション
        r: y軸の幅
        lap_logs: ドライバーごとのラップ
        observations: 計算済みの車番ごとの前順位差。None の場合は内部で計算する。
    """
    ranks = driver_order(session)
    sorted_lap_logs = result_ranked(lap_logs, ranks)
    observations = _resolved_observations(observations, sorted_lap_logs, ahead=True)

    def make_figure(y_max: int | None) -> go.Figure:
        fig = go.Figure()
        all_gaps: list[float] = []
        for driver_laps in sorted_lap_logs:
            driver_observations = observations[driver_laps.get_driver().get_number()]
            all_gaps.extend(_gap_trace(fig, session, driver_laps, driver_observations))
        if y_max is None and all_gaps:
            low, high = min(all_gaps), max(all_gaps)
            span = high - low or max(abs(high), 1)
            padding = span * 0.02
            y_range = [high + padding, low - padding]
        else:
            y_range = [30 if y_max is None else y_max, 0]
        fig.update_layout(
            title="同ラップ前順位通過との差",
            xaxis={"title": "Lap Number", "gridcolor": "#d9d9d9"},
            yaxis={"title": "Gap (s)", "range": y_range, "gridcolor": "#d9d9d9"},
            hovermode="x unified",
            legend={"traceorder": "normal"},
            margin={"l": 70, "r": 30, "t": 60, "b": 60},
        )
        return fig

    output_path = f"{filepath}/{filename}.png"
    save_plotly(make_figure(None), output_path, log, width=1920, height=1080)
    if r is not None:
        output_path = f"{filepath}/{filename}_{r}.png"
        save_plotly(make_figure(r), output_path, log, width=1920, height=1080)


@tracer.start_as_current_span("gap_to_top")
def gap_to_top_graph(log: WarningLoggerLike, filepath: str, filename: str, session: Session, r: int | None,
                     lap_logs: list[DriverLaps], *,
                     observations: GapObservationsByDriver | None = None):
    """x = ラップ番号, y = トップとのギャップのドライバーごとの推移
    Args:
        log: ロガー
        filepath: 画像を保存する先のpath
        filename: ファイル名
        session: セッション
        r: y軸の幅
        lap_logs: ドライバーごとのラップ
        observations: 計算済みの車番ごとの首位差。None の場合は内部で計算する。
    """
    ranks = driver_order(session)
    sorted_lap_logs = result_ranked(lap_logs, ranks)
    observations = _resolved_observations(observations, sorted_lap_logs, ahead=False)

    def make_figure(y_max: int) -> go.Figure:
        fig = go.Figure()
        for lap_log in sorted_lap_logs:
            driver_observations = observations[lap_log.get_driver().get_number()]
            _gap_trace(fig, session, lap_log, driver_observations)
        fig.update_layout(
            title="同ラップ首位通過との差",
            xaxis={"title": "Lap Number", "gridcolor": "#d9d9d9"},
            yaxis={"title": "Gap (s)", "range": [y_max, 0], "gridcolor": "#d9d9d9"},
            hovermode="x unified",
            legend={"traceorder": "normal"},
            margin={"l": 70, "r": 30, "t": 60, "b": 60},
        )
        return fig

    output_path = f"{filepath}/{filename}.png"
    save_plotly(make_figure(60), output_path, log, width=1920, height=1080)
    if r is not None:
        output_path = f"{filepath}/{filename}_{r}.png"
        save_plotly(make_figure(r), output_path, log, width=1920, height=1080)


@tracer.start_as_current_span("positions")
def positions(log: WarningLoggerLike, filepath: str, session: Session, lap_logs: list[DriverLaps]):
    """x = ラップ番号, y = ポジションのドライバーごとの推移
    Args:
        log: ロガー
        filepath: 画像を保存する先のpathとファイル名
        session: セッション
        lap_logs: ドライバーごとのラップ
    """
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    for lap_log in lap_logs:
        color = resolve_team_color(lap_log.get_driver().get_team_name(), session)
        span = inclusive_lap_span(lap_log)
        x = [number for number, _ in span]
        y = [lap.position if lap is not None else None for _, lap in span]
        if all(position is None for position in y):
            continue
        line_style = driver_linestyle(session.event.year, lap_log.get_driver().get_number())
        # A line alone cannot show isolated observations.
        marker = "o" if len(y) == 1 or None in y else None
        ax.plot(x, y, linewidth=1, color=color, label=lap_log.get_driver().get_name(),
                linestyle=line_style, marker=marker, markersize=4)

    if ax.get_legend_handles_labels()[0]:
        ax.legend(fontsize='small')
    ax.invert_yaxis()
    ax.set_xlabel("Lap Number [lap]")
    ax.set_ylabel("Position [rank]")
    ax.grid(True)
    save_matplotlib(fig, filepath, log)


@tracer.start_as_current_span("speed_first_10s")
def speed_first_10s(log: WarningLoggerLike, filepath: str, session: Session) -> None:
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    v_min = float('inf')
    v_max = float('-inf')
    for driver in session.drivers:
        result = start_samples(session, driver)
        if result is None:
            log.warning(f"Start telemetry unavailable for {driver}; omitting R-10 series")
            continue
        car_data, _ = result
        driver_number = int(driver)
        ax.plot(
            car_data.TimeSeconds,
            car_data.Speed,
            label=session.get_driver(driver).Abbreviation, linewidth=0.5,
            color=constants.team_color.get(session.event.year, {}).get(driver_number, 'gray'),
            linestyle=driver_linestyle(session.event.year, driver_number)
        )
        v_min = min(v_min, max(0, float(car_data.Speed.min()) - 10))
        v_max = max(v_max, int(car_data.Speed.max()) + 10)
    if v_min == float('inf') or v_max == float('-inf'):
        plt.close(fig)
        return
    ax.set_xlabel("Time since race start [s]")
    ax.set_ylabel("Speed (km/h)")
    ax.set_title("Speed for First 10 Seconds")
    ax.set_ylim(v_min, v_max)
    ax.legend()
    ax.grid()
    save_matplotlib(fig, filepath, log)


@tracer.start_as_current_span("speed_until_turn1")
def speed_until_turn1(log: WarningLoggerLike, filepath: str, session: Session) -> None:
    circuit_info = circuit_info_or_none(session, log)
    if circuit_info is None:
        log.warning("Circuit positions unavailable; omitting R-11")
        return
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    v_min = float('inf')
    v_max = float('-inf')
    for driver in session.drivers:
        result = start_samples(session, driver, until_turn1=True, circuit_info=circuit_info)
        if result is None:
            log.warning(f"Start/corner telemetry unavailable for {driver}; omitting R-11 series")
            continue
        car_data, first_corner_distance = result
        driver_number = int(driver)
        color = constants.team_color.get(session.event.year, {}).get(driver_number, 'gray')
        ax.plot(
            car_data.Distance,
            car_data.Speed,
            label=session.get_driver(driver).Abbreviation, linewidth=0.5,
            color=color,
            linestyle=driver_linestyle(session.event.year, driver_number)
        )
        ax.axvline(first_corner_distance, linestyle='dotted', color=color, linewidth=0.5)
        v_min = min(v_min, max(0, float(car_data.Speed.min()) - 10))
        v_max = max(v_max, int(cast(pandas.Series, car_data.Speed).max()) + 10)
    if v_min == float('inf') or v_max == float('-inf'):
        plt.close(fig)
        return
    ax.set_xlabel("Distance from each driver's start position [m]")
    ax.set_ylabel("Speed (km/h)")
    ax.set_title("Speed until Turn 1")
    ax.set_ylim(v_min, v_max)
    ax.legend()
    ax.grid()
    save_matplotlib(fig, filepath, log)


@tracer.start_as_current_span("tyres")
def tyres(log: WarningLoggerLike, filepath: str, laps: Laps):
    """x = ラップ番号, y = 使用タイヤのドライバーごとの推移
    Args:
        log: ロガー
        filepath:
        laps: セッションの全ラップ
    """
    fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150, layout='tight')
    driver_laps = []
    for driver_number, grouped_laps in laps.groupby('DriverNumber'):
        grouped_laps = grouped_laps.assign(LapNumber=grouped_laps.LapNumber.map(_positive_integer))
        grouped_laps = grouped_laps.dropna(subset=['LapNumber']).sort_values('LapNumber')
        grouped_laps = grouped_laps.drop_duplicates(subset=['LapNumber'], keep='last')
        if grouped_laps.empty:
            continue
        positions = grouped_laps.Position.map(_positive_integer).dropna()
        final_position = float(positions.iloc[-1]) if not positions.empty else float('inf')
        driver_laps.append((str(driver_number), grouped_laps, final_position))
    driver_laps.sort(key=lambda item: (-int(item[1].LapNumber.max()), item[2], item[0]))

    max_lap = 0
    for y, (_, grouped_laps, _) in enumerate(driver_laps):
        previous_stint = object()
        for lap in grouped_laps.itertuples():
            lap_number = int(lap.LapNumber)
            max_lap = max(max_lap, lap_number)
            compound_color = constants.compound_color.get(str(lap.Compound).upper(), 'gray')
            rgb = mpl.colors.to_rgb(compound_color)
            luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
            annotation_color = (0, 0, 0, 0.50) if luminance > 0.55 else (1, 1, 1, 0.72)
            boundary_color = '#222222' if luminance > 0.55 else '#f2f2f2'

            stint = None if pandas.isna(lap.Stint) else lap.Stint
            stint_start = previous_stint != stint
            previous_stint = stint
            tyre_age = _format_tyre_age(lap.TyreLife)
            label = tyre_age
            if stint_start:
                if pandas.isna(lap.FreshTyre):
                    tyre_state = '?'
                else:
                    tyre_state = 'N' if bool(lap.FreshTyre) else 'U'
                label = f"{tyre_age} {tyre_state}"

            ax.barh(
                y=y,
                width=1,
                left=lap_number - 0.5,
                height=0.78,
                color=compound_color,
                edgecolor=(0, 0, 0, 0.22),
                linewidth=0.35,
                zorder=2,
            )
            ax.text(
                lap_number,
                y,
                label,
                ha='center',
                va='center',
                fontsize=5.5,
                color=annotation_color,
                zorder=4,
            )
            if stint_start:
                ax.vlines(
                    lap_number - 0.5,
                    y - 0.39,
                    y + 0.39,
                    color=boundary_color,
                    linewidth=2.2,
                    zorder=3,
                )

    ax.set_yticks(range(len(driver_laps)))
    ax.set_yticklabels([driver_number for driver_number, _, _ in driver_laps])
    if max_lap:
        ax.set_xlim(0.5, max_lap + 0.5)
    ax.set_xlabel('Lap Number [lap]')
    ax.set_ylabel('Driver Number')
    ax.invert_yaxis()
    legend_elements = [mpl.patches.Patch(facecolor=color, edgecolor='black', label=compound)
                       for compound, color in constants.compound_color.items()]
    legend_elements.extend([
        mpl.lines.Line2D([0], [0], color='#222222', linewidth=2.2, label='Stint start / tyre change'),
        mpl.lines.Line2D([], [], color='none', label='Number: tyre age [laps]; N: new; U: used'),
    ])
    ax.legend(
        handles=legend_elements,
        title='Compound',
        loc='upper center',
        bbox_to_anchor=(0.5, -0.10),
        ncol=4,
        fontsize='small',
    )
    ax.set_axisbelow(True)
    ax.grid(True, axis='x', alpha=0.25)
    save_matplotlib(fig, filepath, log)


def _format_tyre_age(value: object) -> str:
    if value is None or value is pandas.NA or value is pandas.NaT:
        return '?'
    age = as_float(value)
    if pandas.isna(age):
        return '?'
    return str(int(age)) if age.is_integer() else f"{age:g}"


def _write_log_lines(log_path: str, rows: Iterable[tuple[str, ...]]) -> None:
    """行リストを1回の書き込みでログファイルに書き出す。

    従来の先頭追記（util.write_to_file_top）と同じ表示順、つまり新しい行ほど上に
    来る順序を維持する。呼び出し側は時刻が昇順になる行を渡す。
    """
    lines = [util.join_with_colon(*values) for values in rows]
    # 空リストでは空文字列を書き、空ファイルを維持する
    content = "".join(f"{line}\n" for line in reversed(lines))
    Path(log_path).write_text(content, encoding="utf-8")


@tracer.start_as_current_span("write_messages")
def write_messages(session: Session, logs_path: str) -> None:
    def log_text(value: object) -> str:
        # pandas 3 infers string columns with NaN for missing FastF1 fields.
        return "None" if pandas.isna(value) else str(value)

    Path(logs_path).mkdir(parents=True, exist_ok=True)
    messages = session.race_control_messages.sort_values('Time')
    rows = (
        (str(row.Time), str(row.Lap), log_text(row.Category), log_text(row.Flag),
         log_text(row.Scope), log_text(row.RacingNumber), log_text(row.Message))
        for row in messages.itertuples(index=False)
    )
    _write_log_lines(f"{logs_path}/race_control.txt", rows)


@tracer.start_as_current_span("write_track_status")
def write_track_status(session: Session, logs_path: str) -> None:
    Path(logs_path).mkdir(parents=True, exist_ok=True)
    statuses = session.track_status.sort_values('Time')
    rows = (
        (str(row.Time), str(row.Status), str(row.Message))
        for row in statuses.itertuples(index=False)
    )
    _write_log_lines(f"{logs_path}/track_status.txt", rows)
