"""
This module is the public package interface for :mod:`dgeg_fuel`.

This package wraps the API behind the Portuguese DGEG fuel-price portal
(precoscombustiveis.dgeg.gov.pt). The client lives in :mod:`dgeg_fuel.client`,
the command line in :mod:`dgeg_fuel.cli`; the names most callers need are
re-exported here, so ``from dgeg_fuel import DGEGFuel`` is enough.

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

from __future__ import annotations  # For postponed evaluation of annotations

from dgeg_fuel.cli import main  # For re-exporting the CLI entry point
from dgeg_fuel.client import (
    EARLIEST_DAILY_AVERAGE,  # For re-exporting the first average date
    RATE_LIMIT,  # For re-exporting the request rate limit
    DGEGFuel,  # For re-exporting the client
)
from dgeg_fuel.exceptions import (
    DGEGError,  # For re-exporting the package error
    RateLimitError,  # For re-exporting the rate-limit error
)
from dgeg_fuel.models import Station  # For re-exporting the station record

#: The package version (kept equal to pyproject.toml and CITATION.cff).
__version__ = "0.4.0"

__all__ = [
    "EARLIEST_DAILY_AVERAGE",
    "RATE_LIMIT",
    "DGEGError",
    "DGEGFuel",
    "RateLimitError",
    "Station",
    "main",
]
