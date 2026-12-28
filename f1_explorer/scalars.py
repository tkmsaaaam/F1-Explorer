"""Checked scalar conversions at pandas and external-data boundaries."""

from collections.abc import Buffer
from math import isfinite
from typing import Any, Callable, cast, TypeVar, Protocol, SupportsFloat, SupportsIndex, SupportsInt, runtime_checkable


def as_float(value: object) -> float:
    if isinstance(value, (int, float, str, bytes, bytearray)):
        return float(value)
    if isinstance(value, (Buffer, SupportsFloat, SupportsIndex)):
        return float(value)
    raise TypeError("Value does not support float conversion")


def positive_integer(value: object) -> int | None:
    """Accept integral lap numbers and ranks without truncating fractional values."""
    if isinstance(value, bool):
        return None
    try:
        number = as_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(number) if number > 0 and number.is_integer() else None


def as_int(value: object) -> int:
    if isinstance(value, (int, float, str, bytes, bytearray)):
        return int(value)
    if isinstance(value, (Buffer, SupportsInt, SupportsIndex)):
        return int(value)
    raise TypeError("Value does not support integer conversion")


@runtime_checkable
class _SecondsValue(Protocol):
    def total_seconds(self) -> float: ...


def as_seconds(value: object) -> float:
    """Read seconds from a timedelta-like value without guessing its unit."""
    if isinstance(value, _SecondsValue):
        return value.total_seconds()
    raise TypeError("Value must provide total_seconds()")


def optional_positive_seconds(value: object) -> float | None:
    """Read a lap or segment time; missing, malformed, or non-positive values are None."""
    try:
        seconds = as_seconds(value)
    except TypeError:
        return None
    return seconds if isfinite(seconds) and seconds > 0 else None


_Value = TypeVar("_Value")


def require_present(value: _Value | None) -> _Value:
    """Read an already checked optional value, retaining its concrete type."""
    if value is None:
        raise TypeError("Expected a present value")
    return value


def call_dynamic(function: object, *args: object, **kwargs: object) -> Any:
    """Call a validated external method whose signature/result are dynamic."""
    if not callable(function):
        raise TypeError("Expected a callable method")
    # PyCharm call inspection does not honor callable() narrowing here.
    # The runtime check proves callability; the signature/result stay dynamic.
    validated = cast(Callable[..., Any], function)
    return validated(*args, **kwargs)
