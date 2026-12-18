"""This module holds shared pytest fixtures: the CLI facade over the fake API, and logger cleanup."""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For the package logger the fixture resets
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pytest  # For the fixture decorators

from dgeg_fuel import cli as dgeg_cli  # For the CLI facade the fixture builds
from fakes import (
    make_client,  # For a client on the fake session
)

if TYPE_CHECKING:
    from collections.abc import Iterator  # For the type of the generator fixture
    from pathlib import Path  # For the type of the temporary path


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dgeg_cli._Cli:
    """This function provides a CLI facade over the fake API, run from a temporary directory."""
    monkeypatch.chdir(tmp_path)
    facade = dgeg_cli._Cli()
    facade._dgeg = make_client()[0]
    return facade


@pytest.fixture(autouse=True)
def _reset_package_logger() -> Iterator[None]:
    """This function undoes any CLI logging setup a test made, so tests stay independent."""
    yield
    log = logging.getLogger("dgeg_fuel")
    for handler in list(log.handlers):
        if getattr(handler, dgeg_cli._CLI_HANDLER_FLAG, False):
            log.removeHandler(handler)
            handler.close()
    log.setLevel(logging.NOTSET)
