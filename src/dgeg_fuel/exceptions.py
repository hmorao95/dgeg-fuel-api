"""
Exceptions raised by :mod:`dgeg_fuel`.

:class:`DGEGError` covers every problem with the DGEG API's answers. Bad user
input (unknown names, malformed dates) raises the built-in ``ValueError``, and
a client asked to go faster than ``RATE_LIMIT`` raises wrapkit's
``RateLimitError``, re-exported here and from :mod:`dgeg_fuel`.
"""

from __future__ import annotations

from wrapkit.http import RateLimitError

__all__ = ["DGEGError", "RateLimitError"]


class DGEGError(RuntimeError):
    """
    Raised when the DGEG API answers with an error or an unexpected shape.

    This covers HTTP errors, non-JSON answers (the portal redirects unknown paths
    to an HTML page), JSON without the usual envelope, and an envelope whose
    ``status`` is ``false`` for a reason other than "nothing found".
    """
