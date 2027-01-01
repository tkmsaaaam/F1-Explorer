"""Optional circuit metadata for report charts."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

import structlog
from f1_explorer.scalars import call_dynamic

if TYPE_CHECKING:
    from fastf1.mvapi import CircuitInfo


_FAILURES: ContextVar[list[str] | None] = ContextVar("f1_explorer_circuit_failures", default=None)


@contextmanager
def circuit_info_failures() -> Iterator[list[str]]:
    """Collect the reasons circuit metadata was unavailable inside the block."""
    failures: list[str] = []
    token = _FAILURES.set(failures)
    try:
        yield failures
    finally:
        _FAILURES.reset(token)


def _record_failure(reason: str) -> None:
    failures = _FAILURES.get()
    if failures is not None:
        failures.append(reason)


def circuit_info_or_none(session, log=None) -> CircuitInfo | None:
    """Treat metadata retrieval failures as missing optional circuit data."""
    if log is None:
        log = structlog.get_logger(__name__)
    try:
        loader: object = getattr(session, "get_circuit_info", None)
        if loader is None:
            return None
        circuit_info = call_dynamic(loader)
    except Exception as exception:
        _record_failure(str(exception))
        log.warning("circuit info unavailable; continuing without circuit metadata",
                    error=str(exception))
        return None
    if circuit_info is None:
        # FastF1 also returns None for HTTP errors, so this may be temporary.
        _record_failure("no circuit data returned")
    return circuit_info
