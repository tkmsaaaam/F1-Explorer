"""Locate and cache the static TimingData stream for a FastF1 session."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable, Mapping

import fastf1
import pandas as pd

from f1_explorer.live_timing import SeparatorEstimationError, first_field, parse_json_stream, session_year
from f1_explorer.sessions import session_definition

DEFAULT_ARCHIVE_URL = "https://livetiming.formula1.com"
ARCHIVE_TIMEOUT_SECONDS = 15
_TIMING_DATA_NAME = "TimingData.jsonStream"


def _session_key(value: Any) -> str:
    """Return a comparison key for a FastF1 or archive session name.

    Keys are casefolded, so only compare them with other ``_session_key``
    results.  Archive spellings such as ``Sprint_Shootout`` normalize to the
    same key as FastF1's canonical name.  Missing names yield an empty string,
    which the caller treats as "cannot identify this session".
    """
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("_", " ").split())
    if not text:
        return ""
    definition = session_definition(text)
    return (definition.fastf1_name if definition is not None else text).casefold()


def _join_url(base: str, path: str) -> str:
    path = str(path).strip()
    if path.startswith("http://") or path.startswith("https://"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    if not path.startswith("/static/"):
        path = "/static" + path
    return base.rstrip("/") + path


def _normalise_path(path: str) -> str:
    path = str(path).strip()
    if path.endswith("/"):
        return path
    return path + "/"


def _walk_dicts(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _path_value(item: Mapping[str, Any]) -> str | None:
    for key in ("Path", "path", "Url", "URL", "url"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _event_identity(session: Any) -> tuple[str, set[str]]:
    """Return the casefolded event location and names FastF1 exposes."""
    event = getattr(session, "event", None)
    if event is None:
        return "", set()

    def field(name: str) -> Any:
        if isinstance(event, (Mapping, pd.Series)):
            return event.get(name)
        return getattr(event, name, None)

    location = field("Location") or field("location")
    location = location.strip().casefold() if isinstance(location, str) else ""
    # FastF1's ``EventName`` and ``OfficialEventName`` mirror the archive's
    # ``Name`` and ``OfficialName``; accept both spellings on either side.
    names: set[str] = set()
    for key in ("EventName", "OfficialEventName", "Name"):
        value = field(key)
        if isinstance(value, str) and value.strip():
            names.add(value.strip().casefold())
    return location, names


def _meeting_location(meeting: Mapping[str, Any]) -> str:
    value = first_field(meeting, "Location", "location")
    return value.strip().casefold() if isinstance(value, str) else ""


def _sessions(meeting: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    value = first_field(meeting, "Sessions", "sessions")
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _meeting_names(meeting: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()
    for key in ("Name", "name", "EventName", "eventName", "OfficialName", "officialName"):
        value = meeting.get(key)
        if isinstance(value, str) and value.strip():
            names.add(value.strip().casefold())
    return names


def _matching_meetings(
    meetings: Sequence[Mapping[str, Any]], location: str, event_names: set[str]
) -> list[Mapping[str, Any]]:
    """Narrow meetings by event name first, then by location.

    A season index can list pre-season testing and a race at the same circuit,
    so a shared location is common; the event name is the stronger signal.
    """
    if event_names:
        named = [meeting for meeting in meetings if _meeting_names(meeting) & event_names]
        if len(named) == 1:
            return named
        if named:
            # Duplicate names are only usable when the location disambiguates.
            narrowed = [
                meeting for meeting in named
                if location and _meeting_location(meeting) == location
            ]
            return narrowed if len(narrowed) == 1 else []
    if location:
        located = [meeting for meeting in meetings if _meeting_location(meeting) == location]
        return located if len(located) == 1 else []
    return []


def _index_entries(index: Any) -> tuple[list[Any], bool] | None:
    """Split a season index into rows and whether they are meetings."""
    nested: Any = None
    if isinstance(index, Mapping):
        nested = index.get("Meetings", index.get("meetings"))
    if nested is None:
        for candidate in _walk_dicts(index):
            value = candidate.get("Meetings", candidate.get("meetings"))
            if isinstance(value, list):
                nested = value
                break
    if nested is not None:
        return (nested, True) if isinstance(nested, list) else None
    entries: list[Any] = index if isinstance(index, list) else [index]
    return entries, any(
        isinstance(row, Mapping) and bool(_sessions(row)) for row in entries
    )


def _find_session_path(index: Any, session: Any) -> str | None:
    """Resolve one session's archive path, or ``None`` when it is ambiguous.

    A meeting-based index is narrowed by the event name FastF1 recorded, then
    by location when names are ambiguous or absent, then by session name; each
    step must match exactly once.  A flat index is matched on session name
    alone.  Ambiguous or missing matches, including a session without its own
    path, return ``None`` so the caller can fall back to FastF1's own path.
    """
    wanted = _session_key(getattr(session, "name", None))
    resolved = _index_entries(index)
    if not wanted or resolved is None:
        return None
    entries, grouped = resolved

    name_keys = ("Name", "name", "SessionName")
    if not grouped:
        # A flat index lists sessions directly, without meeting context.
        matches = [
            row for row in entries
            if isinstance(row, Mapping) and _session_key(first_field(row, *name_keys)) == wanted
        ]
        return _path_value(matches[0]) if len(matches) == 1 else None

    meetings = [row for row in entries if isinstance(row, Mapping)]
    location, event_names = _event_identity(session)
    if location or event_names:
        matches = _matching_meetings(meetings, location, event_names)
        if len(matches) != 1:
            return None
        meetings = matches
    # Without event metadata the session name alone must identify one session
    # across every meeting; anything less specific stays unresolved.

    matches = [
        row for meeting in meetings
        for row in _sessions(meeting)
        if _session_key(first_field(row, *name_keys)) == wanted
    ]
    if len(matches) != 1:
        return None
    # The path must belong to the session itself; a meeting path would fetch a
    # meeting index instead of the session stream.
    return _path_value(matches[0])


def _find_timing_path(index: Any) -> str | None:
    for item in _walk_dicts(index):
        for key, value in item.items():
            if isinstance(value, str) and _TIMING_DATA_NAME.casefold() in value.casefold():
                return value
            if isinstance(key, str) and _TIMING_DATA_NAME.casefold() in key.casefold():
                return value if isinstance(value, str) else key
    if isinstance(index, list):
        for value in index:
            if isinstance(value, str) and _TIMING_DATA_NAME.casefold() in value.casefold():
                return value
    return None


class StaticArchiveClient:
    """Fetch and cache static archive pages with bounded HTTP timeouts."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_ARCHIVE_URL,
        mirror_base_url: str | None = "https://livetiming-mirror.fastf1.dev",
        cache_dir: str | Path | None = None,
        timeout: float = ARCHIVE_TIMEOUT_SECONDS,
        http_get: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.mirror_base_url = mirror_base_url.rstrip("/") if mirror_base_url else None
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.timeout = timeout
        self.http_get = http_get
        self._memory: dict[str, bytes] = {}

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.bin"

    def _request(self, url: str) -> Any:
        # FastF1 authenticates requests to the official timing host only.
        getter = self.http_get or fastf1.Cache.requests_get
        try:
            response = getter(url, timeout=self.timeout)
        except Exception as error:
            raise SeparatorEstimationError(f"archive request failed: {url}") from error
        status = getattr(response, "status_code", 200)
        if status >= 400:
            raise SeparatorEstimationError(f"archive returned HTTP {status}: {url}")
        return response

    def _get_bytes(self, url: str) -> bytes:
        if url in self._memory:
            return self._memory[url]
        cache_path = self._cache_path(url)
        if cache_path is not None and cache_path.is_file():
            data = cache_path.read_bytes()
            self._memory[url] = data
            return data

        try:
            response = self._request(url)
        except SeparatorEstimationError:
            if (not self.mirror_base_url or self.base_url == self.mirror_base_url
                    or not url.startswith(self.base_url + "/")):
                raise
            response = self._request(self.mirror_base_url + url[len(self.base_url):])
        data = getattr(response, "content", None)
        if data is None:
            text = getattr(response, "text", "")
            data = str(text).encode("utf-8")
        if isinstance(data, str):
            data = data.encode("utf-8")
        data = bytes(data)
        self._memory[url] = data
        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(dir=cache_path.parent, delete=False) as file:
                    temporary = Path(file.name)
                    file.write(data)
                    file.flush()
                Path(file.name).replace(cache_path)
            finally:
                if temporary is not None and temporary.exists():
                    temporary.unlink()
        return data

    def _json(self, url: str) -> Any:
        try:
            return json.loads(self._get_bytes(url).decode("utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise SeparatorEstimationError(f"invalid archive JSON: {url}") from error

    def timing_data(self, session: Any) -> list[Any]:
        """Resolve year index -> session path -> session index -> stream."""
        year = session_year(session)
        season_url = _join_url(self.base_url, f"/{year}/Index.json")
        season_index = self._json(season_url)
        session_path = _find_session_path(season_index, session)
        if session_path is None:
            # FastF1's path can locate the static stream when the index omits a meeting.
            session_path = getattr(session, "api_path", None)
        if not session_path:
            raise SeparatorEstimationError(
                "session path is missing from the archive index and FastF1 metadata"
            )
        session_path = _normalise_path(session_path)
        session_index_url = _join_url(self.base_url, session_path + "Index.json")
        session_index = self._json(session_index_url)
        timing_path = _find_timing_path(session_index)
        if timing_path is None:
            timing_path = _normalise_path(session_path) + _TIMING_DATA_NAME
        elif not timing_path.startswith(("/", "http://", "https://")) and not timing_path.startswith(session_path):
            timing_path = session_path + timing_path
        stream_url = _join_url(self.base_url, timing_path)
        raw = self._get_bytes(stream_url).decode("utf-8-sig")
        return parse_json_stream(raw)
