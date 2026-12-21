"""Report outputs sampled by the local FastF1 regression suite."""

import hashlib
import logging
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastf1.core import Session

from f1_explorer.session_quality import collect_quality
from f1_explorer.visualizations import weather
from f1_explorer.visualizations.lap_selection import fastest_laps_by_driver
from f1_explorer.visualizations.race import make_driver_laps_set, write_track_status
from f1_explorer.visualizations.race_metrics import gap_observations_all
from f1_explorer.visualizations.segment_analysis import prepare_segment_car_data, segment_boundary_times
from f1_explorer.visualizations.segment_metrics import segment_durations


def weather_charts(session: Session) -> dict:
    charts = {}

    def capture(fig, filepath, log):
        ax, = fig.axes
        line, = ax.lines
        times = np.asarray(line.get_xdata(), dtype="datetime64[us]").astype("<i8")
        values = np.asarray(line.get_ydata(), dtype="<f8")
        charts[Path(filepath).stem] = {
            "label": ax.get_ylabel(),
            "samples": len(values),
            "sha256": hashlib.sha256(times.tobytes() + values.tobytes()).hexdigest(),
        }
        if Path(filepath).stem == "rainfall":
            charts["rainfall"]["wet_samples"] = int((values == 1).sum())

    with patch.object(weather, "save_matplotlib", capture):
        weather.execute(session, logging.getLogger(__name__), ".")
    return charts


def session_metrics(session: Session, output: Path) -> dict:
    summary, details = collect_quality(session)
    best = fastest_laps_by_driver(session)
    metrics = {
        "deletion_summary": summary["削除ラップ"],
        "deleted_laps": len(details["削除ラップ"]),
        "best_lap_ms": {lap.Driver: round(lap.LapTime.total_seconds() * 1000) for lap in best.values()},
        "weather_charts": weather_charts(session),
    }
    if session.name in {"Race", "Sprint"}:
        write_track_status(session, str(output))
        lines = (output / "track_status.txt").read_text(encoding="utf-8").splitlines()
        metrics["track_status"] = [line.split(" : ")[1] for line in lines]
        drivers = make_driver_laps_set(session.laps)
        gaps = gap_observations_all(drivers, ahead=False)
        # Compare the final recorded crossing on each driver's own lap number.
        final = {}
        for driver in drivers:
            number = driver.driver.number
            status = session.results.loc[str(number), "Status"]
            if status in {"Lapped", "Retired"}:
                last = gaps[number][-1]
                final[driver.driver.name] = {
                    "status": status, "lap": last.lap_number, "leader": last.comparison_number,
                    "gap_ms": None if last.seconds is None else round(last.seconds * 1000),
                    "reason": last.reason,
                }
        metrics["final_crossings"] = final
    else:
        # Fixed distances isolate interpolation from local separator settings.
        boundaries = [0, 1000, 2000, 3000, 4000]
        metrics["boundaries_m"] = boundaries
        segments = {}
        for number, data in prepare_segment_car_data(session).items():
            durations = segment_durations(segment_boundary_times(data, boundaries))
            segments[best[number].Driver] = [None if s is None else round(s * 1000) for s in durations]
        metrics["segments_ms"] = segments
    return metrics
