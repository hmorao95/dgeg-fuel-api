"""
Tidy output and polars conversion; no HTTP.

``tidy=True`` reshapes station prices and daily averages into the long shape
shared with the author's other API wrappers (through :func:`wrapkit.frames.tidy_frame`),
and ``as_polars=True`` converts a result to polars.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, overload  # Typing helpers.

import pandas as pd  # The core tabular data type used throughout the package.

# Shared plumbing of the author's API wrappers: the tidy shape, polars conversion.
from wrapkit.frames import as_polars as _to_polars  # the name is a keyword here
from wrapkit.frames import tidy_frame

from dgeg_fuel.parsing import _PMD_PRICES

if TYPE_CHECKING:
    # polars is an optional extra; only its type is needed at check time.
    import polars as pl

# Measures of the daily averages, in output order, for the tidy ``variable``.
_PMD_MEASURES = ["num_stations", *_PMD_PRICES]


def _tidy_unit(unit: pd.Series[Any]) -> pd.Series[Any]:
    """
    Turn a per-unit label (``litro``, ``kg``) into a price unit (``EUR/litro``).

    Args:
        unit (pd.Series[Any]): The unit each price is quoted per.

    Returns:
        pd.Series[Any]: ``EUR/<unit>`` strings, ``<NA>`` where the unit is
        missing.
    """
    text = unit.astype(pd.StringDtype())
    return ("EUR/" + text).astype(pd.StringDtype())


def _tidy_prices(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Convert a station-price frame to the tidy shape shared by the wrappers.

    The shape is ``date`` (the price's ``updated_at``, local Portuguese time
    as the API gives it, tz-naive), ``station_id`` and ``fuel`` (strings),
    ``value`` (EUR, ``float64``) and ``unit`` (``EUR/<unit>``). Rows are
    sorted by ``station_id``, ``fuel``, then ``date``.

    Args:
        frame (pd.DataFrame): Output of :meth:`DGEGFuel.stations` or
            :meth:`DGEGFuel.station_prices`.

    Returns:
        pd.DataFrame: Exactly ``date, station_id, fuel, value, unit``.
    """
    long = pd.DataFrame(
        {
            "date": frame["updated_at"],
            "station_id": frame["station_id"],
            "fuel": frame["fuel"],
            "value": frame["price"],
            "unit": _tidy_unit(frame["price_unit"]),
        },
    )
    # wrapkit applies the shared column order, dtypes and sort.
    return tidy_frame(long, ["station_id", "fuel"])


def _tidy_daily(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Convert the daily-average frame to the tidy shape shared by the wrappers.

    One call returns several measures per day and fuel, so they are melted
    into a ``variable`` column: ``date``, ``fuel``, ``variable``, ``value``
    (``float64``) and ``unit`` (``EUR/<unit>`` for the prices, ``<NA>`` for
    ``num_stations``). Rows are sorted by ``fuel``, ``variable``, then
    ``date``.

    Args:
        frame (pd.DataFrame): Output of :meth:`DGEGFuel.daily_averages`.

    Returns:
        pd.DataFrame: Exactly ``date, fuel, variable, value, unit``.
    """
    long = frame.melt(
        id_vars=["date", "fuel", "unit"],
        value_vars=_PMD_MEASURES,
        var_name="variable",
        value_name="value",
    )
    long["unit"] = _tidy_unit(long["unit"]).mask(long["variable"] == "num_stations")
    # wrapkit applies the shared column order, dtypes and sort; ``variable`` is
    # a dimension here, so it is kept.
    return tidy_frame(long, ["fuel", "variable"])


@overload
def _finish(frame: pd.DataFrame, *, as_polars: Literal[False]) -> pd.DataFrame: ...


@overload
def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame: ...


def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame:
    """
    Return ``frame``, converted to polars when asked.

    Args:
        frame (pd.DataFrame): The result.
        as_polars (bool): Convert to a ``polars.DataFrame``.

    Returns:
        pd.DataFrame | pl.DataFrame: The frame, as pandas or polars.
    """
    # wrapkit imports polars (an optional extra) only when asked.
    return _to_polars(frame, "dgeg-fuel-api") if as_polars else frame
