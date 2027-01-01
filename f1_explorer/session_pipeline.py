"""Shared lifecycle for the Practice, Qualifying, and Race report entrypoints."""

import datetime
from collections.abc import Callable
from pathlib import Path

import fastf1
import structlog
from opentelemetry import trace

from f1_explorer import config as config_module
from f1_explorer.analysis_state import (
    build_fingerprint, invalidate_success_manifest, manifest_path, should_skip,
    write_success_manifest, session_input_fingerprint, session_is_finished,
)
from f1_explorer.circuit import circuit_info_failures
from f1_explorer.config import CONFIG_PATH
from f1_explorer.sessions import SESSION_TABLE, fastf1_identifier
from f1_explorer.separator_estimator import persist_resolution, resolve_separators
from f1_explorer.visualizations import weekend
from f1_explorer.visualizations.output import session_output_dir, session_report_dir
from f1_explorer.visualizations.quality import tyre_corrections
from f1_explorer.visualizations.report import SessionReport

tracer = trace.get_tracer(__name__)


def run_session(
    category: config_module.SessionCategory,
    *,
    entrypoint: Path,
    start_at: Callable[[fastf1.core.Session], datetime.datetime | None],
    figures: Callable[[fastf1.core.Session, config_module.Config, structlog.stdlib.BoundLogger, Path],
                      tuple[Path, ...]],
    force: bool = False,
    refresh_separators: bool = False,
) -> int:
    """Load and analyze one session and write its report and success manifest.

    The ``figures`` callback runs inside the report context (so ``save_plotly``
    and ``register_plotly`` attach figures to the report), after separators
    have been resolved into ``config``, and before ``report.write``.  Its
    return value lists additional outputs that join the manifest's extra and
    required output paths.
    """
    codes, label = {
        config_module.SessionCategory.FreePractice: ("FP", "Practice"),
        config_module.SessionCategory.Qualifying: ("Q or SQ", "Qualifying"),
        config_module.SessionCategory.Race: ("R or S", "Race"),
    }[category]
    names = " or ".join(item.fastf1_name for item in SESSION_TABLE.values() if item.category == category)
    is_race = category == config_module.SessionCategory.Race
    if is_race and refresh_separators:
        # The CLI cannot reach this, but the API must not pretend to refresh:
        # race skips all separator work, so a "refresh" would only force a
        # regeneration with unchanged separators.
        raise ValueError("refresh_separators is not supported for Race")
    log = config_module.log()
    try:
        config = config_module.load_config()
    except Exception as exception:
        log.warning('setup is failed', args=exception.args)
        return 1

    if config.get_session_category() != category:
        log.warning(f"{config.get_session()} is not {codes}. \"Session\" needs to be set to {codes}.")
        return 1
    config_module.fast_f1()
    try:
        year = config.get_year()
        code = config.get_session()
        session = fastf1.get_session(year, config.get_round(), fastf1_identifier(year, code))
    except Exception as exception:
        log.warning('setup is failed', args=exception.args)
        return 1

    start = start_at(session)
    if start is None:
        log.warning(f"{session.name} is not {names}.")
        return 1
    if datetime.datetime.now().astimezone() < start:
        log.warning(
            f"{session.event.year} Race {session.event.RoundNumber} {session.event.EventName} {label} is not started."
        )
        return 0

    output_dir = session_output_dir(session)
    report_dir = session_report_dir(session)
    # Race has no separator/config persistence and retains its pre-load source hash.
    fingerprint = build_fingerprint(entrypoint, entrypoint.resolve().parent) if is_race else None
    with tracer.start_as_current_span("session.load"):
        try:
            # FastF1 derives deleted laps from race control messages.
            with tyre_corrections() as corrections:
                session.load()
            loaded_at = datetime.datetime.now(datetime.UTC)
        except Exception:
            invalidate_success_manifest(report_dir)
            raise
    complete = session_is_finished(session)
    session_input = session_input_fingerprint(session, include_messages=True) if complete else None
    separator_resolution = None
    if SESSION_TABLE[config.get_session()].uses_separators:
        # Load first: resolve_separators needs loaded laps, and the unsaved
        # separator it estimates is an input to this report, so the reuse
        # check below must come after both.
        with tracer.start_as_current_span("resolve_separators"):
            separator_resolution = resolve_separators(
                session,
                CONFIG_PATH,
                refresh=refresh_separators,
                log=log,
            )
        config.set_separator(separator_resolution.separators, separator_resolution.boundaries)
        log.info("mini segment separator source", source=separator_resolution.source,
                 separators=separator_resolution.separators)
    identity = {
        "year": int(config.get_year()),
        "round": int(config.get_round()),
        "session": session.name,
        "entrypoint": entrypoint.name,
    }
    if SESSION_TABLE[config.get_session()].uses_separators:
        fingerprint = build_fingerprint(entrypoint, entrypoint.resolve().parent, CONFIG_PATH)
    try:
        tyre_snapshot = weekend.collect_tyre_snapshot(session, log)
    except Exception:
        invalidate_success_manifest(report_dir)
        raise
    if tyre_snapshot.fingerprint is None:
        session_input = None
    elif session_input is not None:
        session_input = {**session_input, "weekend_tyres": tyre_snapshot.fingerprint,
                         "tyre_corrections": corrections}
    if (separator_resolution is None or not separator_resolution.pending_save) and should_skip(
        manifest_path(report_dir), fingerprint, identity, force=force or refresh_separators,
        session_input=session_input, complete=complete,
    ):
        log.info("Analysis skipped; session inputs, weekend tyres and environment match the successful report")
        return 0
    invalidate_success_manifest(report_dir)
    report = SessionReport(session, output_dir, report_dir=report_dir)
    report.loaded_at = loaded_at
    report.corrections = corrections
    if separator_resolution is not None:
        report.separator_source = separator_resolution.source
        if separator_resolution.source == "configured_fallback":
            report.separator_note = "ミニセグメント境界を推定できなかったため、旧形式の距離配列を境界候補に選びました。"
        elif separator_resolution.source == "fallback_corners":
            report.separator_note = "ミニセグメント境界を推定できなかったため、コーナー設定を境界候補に選びました。"
        elif refresh_separators and separator_resolution.source == "saved_auto":
            report.separator_note = "ミニセグメント境界を再推定できなかったため、この開催の保存値を境界候補に選びました。"
    with report:
        config.set_attribute_to_span()
        with circuit_info_failures() as circuit_failures:
            extra_outputs = figures(session, config, log, output_dir)
        weekend.save_tyre_figure(tyre_snapshot.aggregate, log)
        report.write(scan_existing=False)
        persisted = False
        if separator_resolution is not None:
            try:
                persisted = persist_resolution(
                    separator_resolution, CONFIG_PATH, session, refresh=refresh_separators
                )
            except Exception as exception:
                log.warning("automatic separators were not saved", error=str(exception))
            if separator_resolution.pending_save and not persisted:
                # The config hash cannot identify the boundaries used in this report.
                return 0
        if circuit_failures:
            # The input hash does not cover circuit data, so a success manifest
            # would keep the incomplete report after the data becomes available.
            log.warning("report is not reusable; circuit info was unavailable", reason=circuit_failures[0])
            return 0
        if complete and session_input is not None:
            if persisted:
                # A successful save is the only thing that changes the
                # configuration hash recorded by the manifest. Re-hashing the
                # whole tree otherwise repeats work without changing the key.
                fingerprint = build_fingerprint(entrypoint, entrypoint.resolve().parent, CONFIG_PATH)
            write_success_manifest(
                report_dir,
                fingerprint,
                identity,
                extra_output_paths=(*report.written_output_paths(), *extra_outputs),
                required_output_paths=(report.report_dir / "report.html", *report.required_png_paths(),
                                       *extra_outputs),
                session_input=session_input,
            )
    return 0
