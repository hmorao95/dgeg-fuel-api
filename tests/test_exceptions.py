"""Tests for :mod:`dgeg_fuel.exceptions`."""

from __future__ import annotations

from wrapkit import http

import dgeg_fuel
from dgeg_fuel import exceptions


def test_hierarchy() -> None:
    """The exception classes keep their bases and their re-exports."""
    assert issubclass(exceptions.DGEGError, RuntimeError)
    assert exceptions.RateLimitError is http.RateLimitError
    assert dgeg_fuel.DGEGError is exceptions.DGEGError
    assert dgeg_fuel.RateLimitError is exceptions.RateLimitError
