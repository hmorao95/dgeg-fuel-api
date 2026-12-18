"""This module tests the package interface: exports and versions."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the repository root

import dgeg_fuel  # For the package version and exports
from dgeg_fuel import cli  # For the CLI entry point


def test_version_matches_citation_and_readme() -> None:
    """This function checks that pyproject.toml, CITATION.cff, the README citation and the package agree."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    readme = (root / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert dgeg_fuel.__version__ == version
    assert f'version: "{version}"' in citation
    assert f"*dgeg-fuel-api* (version {version})" in readme


def test_public_names() -> None:
    """This function checks that the package exports the same names as before the move to modules."""
    assert sorted(dgeg_fuel.__all__) == [
        "DGEGError",
        "DGEGFuel",
        "EARLIEST_DAILY_AVERAGE",
        "RATE_LIMIT",
        "RateLimitError",
        "Station",
        "main",
    ]
    assert dgeg_fuel.main is cli.main
