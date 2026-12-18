"""This module tests :mod:`dgeg_fuel.exceptions`."""

from __future__ import annotations  # For postponed evaluation of annotations

from wrapkit import http  # For wrapkit's rate-limit error

import dgeg_fuel  # For the package-level re-exports
from dgeg_fuel import exceptions  # For the exceptions module under test


def test_hierarchy() -> None:
    """This function checks that the exception classes keep their bases and their re-exports."""
    assert issubclass(exceptions.DGEGError, RuntimeError)
    assert exceptions.RateLimitError is http.RateLimitError
    assert dgeg_fuel.DGEGError is exceptions.DGEGError
    assert dgeg_fuel.RateLimitError is exceptions.RateLimitError
