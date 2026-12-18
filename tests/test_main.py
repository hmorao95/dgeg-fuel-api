"""This module tests ``python -m dgeg_fuel``."""

from __future__ import annotations  # For postponed evaluation of annotations

import os  # For the environment of the child process
import subprocess  # For running ``python -m dgeg_fuel``  # ruff: ignore[suspicious-subprocess-import] - runs python -m dgeg_fuel --help
import sys  # For the running Python interpreter
from pathlib import Path  # For the repository root

from dgeg_fuel import __main__ as entry  # For the ``__main__`` module under test
from dgeg_fuel import cli  # For the console-script entry point

ROOT = Path(__file__).resolve().parents[1]


def test_main_module_runs_cli() -> None:
    """This function checks that ``python -m dgeg_fuel`` runs the console-script entry point."""
    assert vars(entry)["cli"] is cli.cli


def test_python_dash_m_help() -> None:
    """This function checks that ``python -m dgeg_fuel --help`` shows the help and exits 0."""
    result = subprocess.run(
        [sys.executable, "-m", "dgeg_fuel", "--help"],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PAGER": "cat",
            "PYTHONPATH": str(ROOT / "src"),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        },
        timeout=120,
    )
    assert result.returncode == 0
    assert "--log_level" in result.stdout + result.stderr
