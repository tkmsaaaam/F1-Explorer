"""Chrome and synthetic reports shared by the local browser checks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pandas as pd
import pytest

from f1_explorer.visualizations import (
    long_runs, qualifying_attack, race_pace, race_pair_gap, race_tire_trend, race_undercut,
)
from f1_explorer.visualizations.report import SessionReport
from tests.test_qualifying_attack import _lap as qualifying_lap
from tests.test_tire_pace_trend import _practice_laps
from tests.test_undercut import _build_laps

if TYPE_CHECKING:
    from .page import Chrome, Page


@pytest.fixture(scope="session")
def chrome(tmp_path_factory) -> Iterator[Chrome]:
    # Ordinary discovery also loads this file, so it must not need the browser packages.
    from .page import launch_chrome

    with launch_chrome(tmp_path_factory.mktemp("chrome")) as browser:
        yield browser


def _race(folder: Path) -> SessionReport:
    """Three cars with stops one to four laps apart.

    Some menu entries hold the same rows, as in real races without extra exclusions.
    """
    laps = _build_laps(
        {1: [(5, 89.0, 20.0, 90.0)], 2: [(6, 90.0, 20.0, 90.5)], 3: [(9, 91.0, 21.0, 90.0)]},
        max_lap=14, offsets={1: 3.0, 2: 0.0, 3: 3.5}, lap_times={1: 90.0, 2: 90.4, 3: 90.2})
    wear = laps["DriverNumber"].map({"1": 0.05, "2": 0.11, "3": -0.02}) * laps["TyreLife"]
    laps["LapTime"] += pd.to_timedelta(wear, unit="s")
    session = SimpleNamespace(name="Race", results=None, laps=laps)
    report = SessionReport(session, folder)
    with report:
        for card in (race_pace, race_pair_gap, race_tire_trend, race_undercut):
            card.execute(session, MagicMock(), folder)
    return report


def _practice(folder: Path) -> SessionReport:
    session = SimpleNamespace(name="Practice 1", results=None, laps=_practice_laps([
        {"DriverNumber": str(number), "Driver": f"D{number}", "LapNumber": lap, "TyreLife": lap,
         "LapTime": 90.0 + number / 10 + lap * slope}
        for number, slope in ((1, 0.05), (2, -0.02), (3, 0.11)) for lap in range(1, 8)
    ]))
    report = SessionReport(session, folder)
    with report:
        long_runs.execute_tire_pace_trend(session, MagicMock(), output_dir=folder)
    return report


def _qualifying(folder: Path) -> SessionReport:
    def segment(*cars: tuple[int, float, float]) -> pd.DataFrame:
        return pd.DataFrame([
            qualifying_lap(number, lap, seconds, (seconds / 3,) * 3, deleted=number == 4 and lap == 2)
            for number, *times in cars for lap, seconds in enumerate(times, 1)])

    session = SimpleNamespace(name="Qualifying", results=pd.DataFrame(), drivers=["1", "4", "16"])
    report = SessionReport(session, folder)
    with report:
        qualifying_attack.execute(session, MagicMock(), folder, periods=[
            ("Q1", segment((1, 81.0, 80.0), (4, 80.1, 80.05), (16, 80.5, 80.2))),
            ("Q2", segment((1, 79.6, 79.8), (4, 79.5, 79.9))), ("Q3", None)])
    return report


@pytest.fixture(scope="session")
def reports(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("reports")
    builders = {"race": _race, "practice": _practice, "qualifying": _qualifying}
    return {name: build(root / name).write(root / name / "report.html", scan_existing=False)
            for name, build in builders.items()}


@pytest.fixture
def open_page(chrome, reports) -> Iterator[Callable[..., Page]]:
    """Open a report by session name; fail if the page raised any script error."""
    pages: list[Page] = []

    def load(session: str, fragment: str = "") -> Page:
        pages.append(chrome.open(reports[session].as_uri() + fragment))
        return pages[-1]

    yield load
    errors = [error for page in pages for error in page.errors()]
    for page in pages:
        page.close()
    assert not errors
