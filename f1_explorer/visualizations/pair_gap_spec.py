"""Shared vocabulary for the any-two-car gap card (R-19).

Kept in a leaf module so the figure builder and the offline HTML detail
renderer share one definition of event/flag labels without importing each
other through the report package.
"""

from __future__ import annotations

from typing import TypeAlias

EventStyle: TypeAlias = tuple[str, str, str]
StatusStyle: TypeAlias = tuple[str, str]

EVENT_KINDS = ("pit", "tyre_change", "penalty", "penalty_served", "position_reversal")
EVENT_STYLES: dict[str, EventStyle] = {
    "pit": ("ピット", "circle", "#d97706"),
    "tyre_change": ("タイヤ交換", "diamond", "#0d9488"),
    "penalty": ("ペナルティ", "triangle-up", "#dc2626"),
    "penalty_served": ("ペナルティ消化", "triangle-down", "#db2777"),
    "position_reversal": ("順位逆転", "star", "#7c3aed"),
}
STATUS_STYLES: dict[str, StatusStyle] = {
    "red_flag": ("赤旗", "rgba(220,38,38,0.16)"),
    "safety_car": ("SC", "rgba(234,88,12,0.18)"),
    "virtual_safety_car": ("VSC", "rgba(217,119,6,0.16)"),
}
STATUS_PRIORITY = {"red_flag": 0, "safety_car": 1, "virtual_safety_car": 2}


def pair_key(a: int, b: int) -> str:
    """Unordered key shared by the event cache and the offline HTML details."""
    return f"{min(a, b)}-{max(a, b)}"
