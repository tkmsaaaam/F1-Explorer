"""Typed collection of a driver's race laps."""

from dataclasses import dataclass
from typing import Mapping

from f1_explorer.visualizations.domain.driver import Driver
from f1_explorer.visualizations.domain.lap import Lap


@dataclass(slots=True, eq=False)
class DriverLaps:
    """Laps indexed by their race lap number.

    Each instance copies the input mapping into a mutable dictionary so
    callers can add laps as timing data arrives.

    Equality and hashing use object identity. Two instances with the same
    driver and laps are distinct dictionary keys, and adding laps leaves
    each key valid.
    """

    driver: Driver
    laps: dict[int, Lap]

    def __init__(self, driver: Driver, laps: Mapping[int, Lap]):
        self.driver = driver
        self.laps = {int(number): lap for number, lap in laps.items()}

    def get_driver(self) -> Driver:
        return self.driver

    def get_laps(self) -> dict[int, Lap]:
        return self.laps

