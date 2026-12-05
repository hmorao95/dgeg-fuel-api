"""
Public package interface for :mod:`dgeg_fuel`.

This package wraps the API behind the Portuguese DGEG fuel-price portal
(precoscombustiveis.dgeg.gov.pt). The implementation lives in
:mod:`dgeg_fuel.core`; the names most callers need are re-exported here, so
``from dgeg_fuel import DGEGFuel`` is enough.

Exports:
    DGEGFuel: The client for the catalogues, station prices, station details and
        daily national averages.
    DGEGError: Raised when the API answers with an error or an unexpected shape.
    Station: The record returned by :meth:`DGEGFuel.station`.
    EARLIEST_DAILY_AVERAGE: The first date of the daily-average history.
    RATE_LIMIT: The request limit the client enforces (one per second).
    RateLimitError: Raised when a client is asked to go faster than
        ``RATE_LIMIT``.
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations

from wrapkit.http import RateLimitError

from dgeg_fuel.core import (
    EARLIEST_DAILY_AVERAGE,
    RATE_LIMIT,
    DGEGError,
    DGEGFuel,
    Station,
    main,
)

__all__ = [
    "EARLIEST_DAILY_AVERAGE",
    "RATE_LIMIT",
    "DGEGError",
    "DGEGFuel",
    "RateLimitError",
    "Station",
    "main",
]
