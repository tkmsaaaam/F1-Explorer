"""Selected long-run phases, independent of FastF1 input objects."""
from dataclasses import dataclass
from typing import Literal

from f1_explorer.visualizations.domain.driver import Driver

LongRunScope = Literal["lap", "phase"]


@dataclass(frozen=True, slots=True)
class LongRunPoint:
    lap_number: int
    tyre_age: float | None
    lap_time_seconds: float


@dataclass(frozen=True, slots=True)
class LongRun:
    driver: Driver
    stint_id: int | None
    phase_index: int
    compound: str
    points: tuple[LongRunPoint, ...]

    def __post_init__(self) -> None:
        # Selection/plotting code indexes points[0] and points[-1] unguarded.
        if not self.points:
            raise ValueError("LongRun requires at least one point.")


@dataclass(frozen=True, slots=True)
class LongRunDecision:
    driver: Driver
    stint_id: int | None
    compound: str
    lap_numbers: tuple[int | None, ...]
    start_time: str | None
    scope: LongRunScope
    accepted: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LongRunSelection:
    runs: tuple[LongRun, ...]
    decisions: tuple[LongRunDecision, ...]
