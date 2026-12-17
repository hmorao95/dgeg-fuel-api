"""
Run the command-line interface as ``python -m dgeg_fuel``.

The ``dgeg-fuel`` console script runs the same :func:`dgeg_fuel.cli.cli`.
"""

from dgeg_fuel.cli import cli

if __name__ == "__main__":
    cli()
