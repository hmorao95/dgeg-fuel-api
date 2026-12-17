"""Shared pytest fixtures: the CLI facade over the fake API, and logger cleanup."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from dgeg_fuel import cli as dgeg_cli
from fakes import (
    make_client,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dgeg_cli._Cli:
    """A CLI facade over the fake API, run from a temporary directory."""
    monkeypatch.chdir(tmp_path)
    facade = dgeg_cli._Cli()
    facade._dgeg = make_client()[0]
    return facade


@pytest.fixture(autouse=True)
def _reset_package_logger() -> Iterator[None]:
    """Undo any CLI logging setup a test made, so tests stay independent."""
    yield
    log = logging.getLogger("dgeg_fuel")
    for handler in list(log.handlers):
        if getattr(handler, dgeg_cli._CLI_HANDLER_FLAG, False):
            log.removeHandler(handler)
            handler.close()
    log.setLevel(logging.NOTSET)
