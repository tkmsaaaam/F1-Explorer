"""Undercut / overcut verification in Race/Sprint reports (R-21).

Reuses R-18's lap classification and traffic estimate so annotations stay
consistent with the other race-pace analyses, and R-19's same-lap crossing
difference basis for the A−B gap.
"""

from __future__ import annotations

from pathlib import Path

import pandas
from fastf1.core import Session
from opentelemetry import trace

from f1_explorer.visualizations.output import WarningLoggerLike, resolve_output_dir, save_plotly
from f1_explorer.visualizations.race import make_driver_laps_set
from f1_explorer.visualizations.race_metrics import gap_observations_all
from f1_explorer.visualizations.race_pace import TRAFFIC_GAP_SECONDS, classify_laps, traffic_flags
from f1_explorer.visualizations.session_order import driver_order
from f1_explorer.visualizations.undercut import (
    compute_undercut_analysis, build_undercut_figure,
)

tracer = trace.get_tracer(__name__)


@tracer.start_as_current_span("race_undercut")
def execute(session: Session, log: WarningLoggerLike, output_dir: str | Path) -> None:
    """Build the R-21 undercut/overcut card, or skip when no candidates exist."""
    laps = session.laps
    if not isinstance(laps, pandas.DataFrame) or laps.empty or "DriverNumber" not in laps.columns:
        log.info("Skipping undercut/overcut: no lap records")
        return
    records = classify_laps(laps)
    driver_laps = make_driver_laps_set(laps)
    traffic = traffic_flags(records, gap_observations_all(driver_laps, ahead=True))
    analysis = compute_undercut_analysis(
        laps, driver_laps, traffic, driver_order(session),
        traffic_threshold=TRAFFIC_GAP_SECONDS,
    )
    if not analysis.variants[-1].candidates:
        log.info("Skipping undercut/overcut: no comparable pit-stop windows")
        return
    figure = build_undercut_figure(analysis)
    output_path = resolve_output_dir(session, output_dir) / "undercut_overcut.png"
    save_plotly(figure, output_path, log, width=1920, height=1080)


__all__ = ["execute"]
