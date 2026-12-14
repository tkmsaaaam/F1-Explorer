"""Shared session metadata and decoding for Live Timing data."""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

import pandas as pd

from f1_explorer.scalars import as_int


class SeparatorEstimationError(RuntimeError):
    """Raised when an archive or its data cannot produce reliable boundaries."""


def session_year(session: Any) -> int:
    event: object = getattr(session, "event", None)
    value = getattr(event, "year", None)
    if value is None:
        try:
            value = event["year"] if isinstance(event, (Mapping, pd.Series)) else getattr(session, "year", None)
        except (KeyError, TypeError, IndexError):
            value = getattr(session, "year", None)
    return as_int(value)


def first_field(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def parse_json_stream(raw: str | bytes | Sequence[Any]) -> list[Any]:
    """Parse a TimingData jsonStream without requiring a live connection."""
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig")
    stripped = str(raw).lstrip()
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            pass
    result: list[Any] = []
    for line in str(raw).replace("\r\n", "\n").splitlines():
        line = line.strip()
        if not line:
            continue
        # jsonStream records start with a fixed-width HH:MM:SS:fff timestamp.
        timestamp = line[:12]
        payload = line[12:]
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            try:
                parsed = json.loads(line)
                timestamp = None
            except json.JSONDecodeError:
                continue
        result.append([timestamp, parsed] if timestamp is not None else parsed)
    return result
