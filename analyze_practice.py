import datetime
import argparse
from pathlib import Path

import fastf1
from opentelemetry import trace

from f1_explorer import config as config_module
from f1_explorer.visualizations import run_volume, long_runs, segment_analysis, short_runs, weather
from f1_explorer.visualizations.practice_comparison import make_practice_best, make_practice_speed
from f1_explorer.visualizations.qualifying_telemetry import make_telemetry_comparison, make_track_map_comparison
from f1_explorer.visualizations.output import save_plotly
from f1_explorer.session_pipeline import run_session
from f1_explorer.sessions import session_start_at

tracer = trace.get_tracer(__name__)


@tracer.start_as_current_span("start_at")
def start_at(session: fastf1.core.Session) -> None | datetime.datetime:
    return session_start_at(session, config_module.SessionCategory.FreePractice)


@tracer.start_as_current_span("main")
def main(*, force: bool = False, refresh_separators: bool = False) -> int:
    return run_session(
        config_module.SessionCategory.FreePractice,
        entrypoint=Path(__file__), start_at=start_at, figures=_figures,
        force=force, refresh_separators=refresh_separators,
    )


def _figures(session, config, log, output_dir) -> tuple[Path, ...]:
    log.info(
        f"{session.event.year} Race {session.event['RoundNumber']} {session.event.EventName} {config.get_session()}")

    run_volume.plot_lap_number_by_timing(session, log)
    run_volume.plot_laptime(session, log)
    run_volume.plot_laptime_by_timing(session, log)
    run_volume.plot_laptime_by_lap_number(session, log)

    long_runs.plot_by_tyre_age_and_tyre(session, log)
    long_runs.execute_tire_pace_trend(session, log)

    with tracer.start_as_current_span("make_practice_best"):
        best_figure = make_practice_best(session)
    save_plotly(best_figure, output_dir / 'LapTime.png', log, width=1920, height=1080)
    with tracer.start_as_current_span("make_practice_speed"):
        speed_figure = make_practice_speed(session)
    save_plotly(speed_figure, output_dir / 'SpeedFL.png', log, width=1920, height=1080)

    segment_car_data = segment_analysis.plot_segment_figures(session, config, log, output_dir)
    short_runs.plot_flat_out(session, log)
    short_runs.plot_ideal_best_pair(session, log, output_dir=output_dir)
    short_runs.plot_speed_and_laptime(session, log)
    short_runs.plot_tyre_age_and_laptime(session, log)

    save_plotly(
        make_telemetry_comparison(session, car_data_by_driver=segment_car_data),
        output_dir / "time_distance_delta.png",
        log,
        width=1920,
        height=1080,
    )
    save_plotly(
        make_track_map_comparison(session),
        output_dir / "speed_on_track.png",
        log,
        width=1920,
        height=1080,
    )

    weather.execute(session, log, str(output_dir))

    return ()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze a Formula 1 practice session")
    parser.add_argument("--force", action="store_true", help="re-analyze loaded data; does not refresh FastF1 upstream cache")
    parser.add_argument(
        "--refresh-separators",
        action="store_true",
        help="re-estimate saved circuit separators (does not change them on failure)",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(main(force=args.force, refresh_separators=args.refresh_separators))
