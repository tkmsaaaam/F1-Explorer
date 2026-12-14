"""Select and persist circuit separators for practice and qualifying reports."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd
import structlog

from f1_explorer.atomic_json import write_json_atomic
from f1_explorer.config import legacy_separator, separator_distances
from f1_explorer.live_timing import SeparatorEstimationError, parse_json_stream, session_year as _year
from f1_explorer.scalars import as_float, as_int
from f1_explorer.separator_inference import (
    DistanceLookup,
    LiveTimingLapWindow,
    SeparatorBoundary,
    affected_intervals_from_session,
    build_distance_lookup,
    build_live_timing_lap_windows,
    estimate_separator_boundaries,
    estimate_separator_distances,
)
from f1_explorer.timing_archive import (
    ARCHIVE_TIMEOUT_SECONDS,
    DEFAULT_ARCHIVE_URL,
    StaticArchiveClient,
)

# Keep the original public imports available to analysis scripts.
__all__ = [
    "ARCHIVE_TIMEOUT_SECONDS", "DEFAULT_ARCHIVE_URL", "SEPARATOR_SCHEMA_VERSION",
    "DistanceLookup", "LiveTimingLapWindow", "SeparatorBoundary", "SeparatorEstimationError",
    "SeparatorResolution", "StaticArchiveClient", "affected_intervals_from_session",
    "build_distance_lookup", "build_live_timing_lap_windows", "coerce_separator_boundary",
    "estimate_separator_boundaries", "estimate_separator_distances", "parse_json_stream",
    "persist_resolution", "resolve_separators", "save_scoped_separator",
]

SEPARATOR_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class SeparatorResolution:
    """The separators selected for a report and how they were obtained."""

    separators: list[float]
    source: str
    pending_save: bool = False
    boundaries: list[SeparatorBoundary] = field(default_factory=list)


def _location(session: Any) -> str:
    event: object = getattr(session, "event", None)
    if event is None:
        return ""
    for key in ("Location", "location"):
        try:
            value = event[key] if isinstance(event, (Mapping, pd.Series)) else getattr(event, key, None)
        except (KeyError, TypeError, IndexError):
            value = getattr(event, key, None)
        if value is not None and str(value).strip():
            return str(value).strip()
    return str(getattr(event, "EventName", "")).strip()


def _separator_maps(config: Mapping[str, Any]) -> list[Mapping[str | int, Any]]:
    maps = []
    for key in (
        "separators", "Separators", "auto_separators", "AutoSeparators",
        "separator", "Separator",
    ):
        value = config.get(key)
        if isinstance(value, Mapping):
            maps.append(value)
    return maps


def _location_key(year_map: Mapping, location: str) -> str:
    if location in year_map:
        return location
    return next((key for key in year_map if str(key).casefold() == location.casefold()), location)


def coerce_separator_boundary(value: Any) -> SeparatorBoundary | None:
    """Parse one stored separator entry; distances must be positive and finite."""
    if isinstance(value, SeparatorBoundary):
        candidate = value
    elif isinstance(value, Mapping):
        distance = value.get("distance", value.get("Distance"))
        sector = value.get("sector", value.get("sector_index", value.get("Sector")))
        segment = value.get("segment", value.get("segment_index", value.get("Segment")))
        try:
            candidate = SeparatorBoundary(as_float(distance), as_int(sector), as_int(segment))
        except (OverflowError, TypeError, ValueError):
            return None
    else:
        return None
    if not math.isfinite(candidate.distance) or candidate.distance <= 0:
        return None
    return candidate


def _structured_separator_boundaries(value: Any) -> list[SeparatorBoundary]:
    if isinstance(value, Mapping):
        value = value.get("boundaries", value.get("Boundaries", []))
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    result = []
    for item in value:
        boundary = coerce_separator_boundary(item)
        if boundary is not None:
            result.append(boundary)
    return result


def _saved_resolution(config: Mapping[str, Any], year: int, location: str) -> SeparatorResolution | None:
    for separator_map in _separator_maps(config):
        year_map = separator_map.get(str(year), separator_map.get(year))
        if not isinstance(year_map, Mapping):
            continue
        value = year_map.get(_location_key(year_map, location))
        boundaries = _structured_separator_boundaries(value)
        distances = [item.distance for item in boundaries] if boundaries else separator_distances(value)
        if distances:
            return SeparatorResolution(distances, "saved_auto", boundaries=boundaries)
    return None


def save_scoped_separator(
    config_path: str | Path,
    year: int,
    location: str,
    separators: Sequence[Any],
    boundaries: Sequence[SeparatorBoundary] | None = None,
    *,
    refresh: bool = False,
) -> bool:
    """Atomically add a year/location separator map while retaining settings."""
    path = Path(config_path)
    with path.open("r", encoding="utf-8") as file:
        config = json.load(file)
    if not isinstance(config, dict):
        raise ValueError("config must be a JSON object")
    if not refresh and _saved_resolution(config, year, location):
        return False
    maps = config.get("separators")
    if not isinstance(maps, dict):
        maps = {}
        config["separators"] = maps
    year_map = maps.setdefault(str(int(year)), {})
    if not isinstance(year_map, dict):
        year_map = {}
        maps[str(int(year))] = year_map
    location_key = _location_key(year_map, location)
    structured = []
    for item in (boundaries or _structured_separator_boundaries(separators)):
        boundary = coerce_separator_boundary(item)
        if boundary is not None:
            structured.append(boundary)
    if structured:
        year_map[location_key] = {
            "schema_version": SEPARATOR_SCHEMA_VERSION,
            "boundaries": [boundary.to_dict() for boundary in structured],
        }
    else:
        year_map[location_key] = [round(float(value), 1) for value in separators]
    write_json_atomic(path, config)
    return True


def resolve_separators(
    session: Any,
    config_path: str | Path,
    *,
    refresh: bool = False,
    client: StaticArchiveClient | None = None,
    log: logging.Logger | structlog.stdlib.BoundLogger | None = None,
) -> SeparatorResolution:
    """Select saved boundaries, estimate new ones, or safely fall back."""
    path = Path(config_path)
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        config = {}
    year, location = _year(session), _location(session)
    saved = _saved_resolution(config, year, location)
    if saved and not refresh:
        return saved

    try:
        archive = client or StaticArchiveClient(cache_dir=Path("cache") / "livetiming")
        timing = archive.timing_data(session)
        distance_lookup, track_length = build_distance_lookup(session)
        validation: dict[str, int] = {}
        boundaries = estimate_separator_boundaries(
            timing,
            distance_lookup,
            track_length=track_length,
            affected_intervals=affected_intervals_from_session(session),
            diagnostics=validation,
        )
        if not boundaries:
            raise SeparatorEstimationError("no boundaries with sector and segment identifiers")
        separators = [boundary.distance for boundary in boundaries]
        if log is not None:
            try:
                log.info("live timing mini-segment validation", **validation)
            except TypeError:
                log.info(f"live timing mini-segment validation: {validation}")
    except Exception as error:  # archive is optional; reports must remain usable
        if log is not None:
            try:
                log.warning("automatic separator estimation failed; using fallback", error=str(error))
            except TypeError:
                log.warning(f"automatic separator estimation failed; using fallback: {error}")
        if saved:
            return saved
        legacy = legacy_separator(config)
        return SeparatorResolution(legacy, "fallback_corners" if not legacy else "configured_fallback")

    return SeparatorResolution(separators, "estimated", pending_save=True, boundaries=boundaries)


def persist_resolution(
    resolution: SeparatorResolution,
    config_path: str | Path,
    session: Any,
    *,
    refresh: bool = False,
) -> bool:
    """Return whether this estimate was written to the current configuration."""
    if not resolution.pending_save or resolution.source != "estimated":
        return False
    return save_scoped_separator(
        config_path,
        _year(session),
        _location(session),
        resolution.separators,
        resolution.boundaries,
        refresh=refresh,
    )
