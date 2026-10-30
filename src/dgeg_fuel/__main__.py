"""
Module entry point enabling ``python -m dgeg_fuel``.

Running the package as a module delegates to :func:`dgeg_fuel.core.main`, which
launches the Fire-generated command-line interface, the same as the
``dgeg-fuel`` console script.
"""

from __future__ import annotations

from dgeg_fuel.core import main

if __name__ == "__main__":
    main()
