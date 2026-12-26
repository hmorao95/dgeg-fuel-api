"""
This module is the command-line interface of :mod:`dgeg_fuel`, built with python-fire.

:class:`_Cli` maps each subcommand onto a :class:`~dgeg_fuel.DGEGFuel` method;
:func:`main` runs it with one-line error messages, and :func:`cli` is the
target of the ``dgeg-fuel`` console script and of ``python -m dgeg_fuel``.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For checking the type of the standard streams
import sys  # For the standard streams, switched to UTF-8 when piped
from typing import Any  # For loose dataset arguments

import requests  # For the network errors printed as one line

# Shared plumbing of the author's API wrappers: CLI logging and runner.
from wrapkit.cli import (
    as_text,  # For dates given as numbers
    resolve_out,  # For resolving ``--out`` paths
    run,  # For running Fire with one-line errors
)
from wrapkit.log import (
    LOG_LEVELS,  # For the accepted log levels
    configure_logging,  # For the CLI's console and file handlers
)

from dgeg_fuel.client import (
    DGEGFuel,  # For the client the commands call
    _log,  # For the package logger
)
from dgeg_fuel.exceptions import DGEGError  # For the package error printed as one line
from dgeg_fuel.parsing import _prices_frame  # For a station's price board

# Levels accepted by the CLI's ``--log-level`` flag.
_LOG_LEVELS = LOG_LEVELS

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_dgeg_fuel_cli_handler"


def _configure_logging(level: str = "WARNING", log_file: str | None = None) -> None:
    """
    This function attaches the CLI's console (and optional file) handlers to the package logger.

    Only the command line calls this; the library itself never configures
    logging. Delegates to :func:`wrapkit.log.configure_logging`: colored records
    on stderr (stdout keeps only the command's output), plus, when requested, a
    plain-text file that gets every record down to DEBUG. Calling it again
    replaces the handlers it added earlier rather than stacking duplicates.

    Args:
        level (str): Console threshold, one of ``DEBUG``, ``INFO``, ``WARNING``
            or ``ERROR`` (case-insensitive).
        log_file (str | None): Path of a log file to append to, or ``None`` for
            console logging only.
    """
    configure_logging(_log, level, log_file, flag=_CLI_HANDLER_FLAG)


class _Cli:
    """
    This class is the command-line facade over :class:`DGEGFuel`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with ``--out``
    they are written to a file instead, the suffix picking the format
    (``.xlsx``, ``.parquet``, ``.json``, anything else CSV). A bare output
    filename is written into ``outputs/``.

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level`` and ``--log-file``.
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        This method sets up CLI logging and a default :class:`DGEGFuel` client.

        Tests replace the ``_dgeg`` attribute with a network-mocked client.

        Args:
            log_level (str): Console log threshold: ``DEBUG``, ``INFO``,
                ``WARNING`` (default, quiet) or ``ERROR``. Log lines go to
                stderr, so command output on stdout stays clean.
            log_file (str | None): Append a full DEBUG log with timestamps to
                this file. A bare filename is written into ``outputs/``.
        """
        _configure_logging(log_level, self._resolve_out(log_file) if log_file else None)
        self._dgeg = DGEGFuel()

    # Routes a bare filename into ``outputs/`` (created if needed); a path with
    # a directory part is returned unchanged.
    _resolve_out = staticmethod(resolve_out)

    def _emit(self, dataset: str, out: str | None, **kwargs: Any) -> str:
        """
        This method prints a dataset as text, or writes it to ``out``.

        Args:
            dataset (str): The dataset name (see :meth:`DGEGFuel._frame`).
            out (str | None): Destination file, or ``None`` to print.
            **kwargs (Any): Arguments for the dataset's method.

        Returns:
            str: The rendered table, or a status line naming the file written.
        """
        if not out:
            frame = self._dgeg._frame(dataset, kwargs)  # ruff: ignore[private-member-access] - the facade shares the dispatcher
            return frame.to_string(index=False) if not frame.empty else "No rows."
        out = self._resolve_out(out)
        low = out.lower()
        if low.endswith((".xlsx", ".xls")):
            written = self._dgeg.to_excel(out, dataset, **kwargs)
        elif low.endswith(".parquet"):
            written = self._dgeg.to_parquet(out, dataset, **kwargs)
        elif low.endswith(".json"):
            written = self._dgeg.to_json(out, dataset, **kwargs)
        else:
            written = self._dgeg.to_csv(out, dataset, **kwargs)
        return f"Wrote {written}"

    def fuel_types(self, out: str | None = None) -> str:
        """
        This method lists the fuel types and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("fuel_types", out)

    def brands(self, out: str | None = None) -> str:
        """
        This method lists the station brands and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("brands", out)

    def station_types(self, out: str | None = None) -> str:
        """
        This method lists the station types and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("station_types", out)

    def districts(self, out: str | None = None) -> str:
        """
        This method lists the districts and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("districts", out)

    def municipalities(
        self, district: str | None = None, out: str | None = None
    ) -> str:
        """
        This method lists municipalities, optionally within one district.

        Args:
            district (str | None): District id or name.
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("municipalities", out, district=district)

    def stations(
        self,
        fuels: Any = None,  # ruff: ignore[any-type] - Fire passes str, int or tuple
        brand: str | None = None,
        station_type: str | None = None,
        district: str | None = None,
        municipalities: Any = None,  # ruff: ignore[any-type] - Fire passes str, int or tuple
        out: str | None = None,
        tidy: bool = False,
    ) -> str:
        """
        This method searches stations and their current prices.

        Args:
            fuels (Any): Fuel ids or names, comma-separated.
            brand (str | None): Brand id or name.
            station_type (str | None): Station-type id or name.
            district (str | None): District id or name.
            municipalities (Any): Municipality ids or names, comma-separated.
            out (str | None): Write to this file instead of printing.
            tidy (bool): Use the shared tidy shape (``date, station_id, fuel,
                value, unit``).

        Returns:
            str: The table, or a status line.
        """
        return self._emit(
            "stations",
            out,
            fuels=fuels,
            brand=brand,
            station_type=station_type,
            district=district,
            municipalities=municipalities,
            tidy=bool(tidy),
        )

    def station(
        self, station_id: int, out: str | None = None, tidy: bool = False
    ) -> str:
        """
        This method shows one station's details and prices, or writes its prices to ``out``.

        Args:
            station_id (int): The station id.
            out (str | None): Write the price board to this file instead.
            tidy (bool): Write the price board in the shared tidy shape.

        Returns:
            str: The details and price board, or a status line.
        """
        if out:
            return self._emit(
                "station_prices", out, station_id=station_id, tidy=bool(tidy)
            )
        info = self._dgeg.station(station_id)
        hours = "; ".join(f"{k}: {v}" for k, v in info.opening_hours.items() if v)
        lines = [
            f"{info.name} ({info.brand}, {info.station_type})",
            f"{info.address}, {info.postal_code} {info.locality}",
            f"{info.municipality}, {info.district} ({info.latitude}, {info.longitude})",
            f"Hours: {hours or 'n/a'}",
            f"Services: {', '.join(info.services) or 'n/a'}",
            f"Payment: {', '.join(info.payment_methods) or 'n/a'}",
            "",
        ]
        board = _prices_frame(info)
        return "\n".join(lines) + board.drop(columns="station_id").to_string(
            index=False
        )

    def daily_averages(
        self,
        fuels: Any = None,  # ruff: ignore[any-type] - Fire passes str, int or tuple
        start: str | None = None,
        end: str | None = None,
        out: str | None = None,
        tidy: bool = False,
    ) -> str:
        """
        This method downloads daily national average prices.

        The mean is weighted by the quantities sold and after discounts. The
        minimum, the maximum and ``price_std`` change their meaning on 28
        September 2021 (see the notes on the data in the README).

        Args:
            fuels (Any): Fuel ids or names, comma-separated; all if omitted.
            start (str | None): First day, ``YYYY-MM-DD`` (default: 30 days ago).
            end (str | None): Last day, ``YYYY-MM-DD`` (default: today).
            out (str | None): Write to this file instead of printing.
            tidy (bool): Use the shared tidy shape (``date, fuel, variable,
                value, unit``).

        Returns:
            str: The table, or a status line.
        """
        return self._emit(
            "daily_averages",
            out,
            fuels=fuels,
            start=as_text(start),
            end=as_text(end),
            tidy=bool(tidy),
        )

    def update_csv(
        self,
        path: str,
        dataset: str = "daily_averages",
        fuels: Any = None,  # ruff: ignore[any-type] - Fire passes str, int or tuple
        start: str | None = None,
        end: str | None = None,
        tidy: bool = False,
        station_id: int | None = None,
        brand: str | None = None,
        station_type: str | None = None,
        district: str | None = None,
        municipalities: Any = None,  # ruff: ignore[any-type] - Fire passes str, int or tuple
    ) -> str:
        """
        This method incrementally updates a CSV (``dgeg-fuel update-csv PATH ...``).

        Args:
            path (str): The CSV to create or update; a bare name goes to
                ``outputs/``.
            dataset (str): ``daily_averages`` (default), ``stations`` or
                ``station_prices`` (both a log of price changes).
            fuels (Any): Fuel ids or names, comma-separated; all if omitted
                (not used by ``station_prices``).
            start (str | None): First day for ``daily_averages`` (default: 30
                days before the last stored day; on a first run, 30 days ago).
            end (str | None): Last day for ``daily_averages``.
            tidy (bool): Keep the file in the shared tidy shape.
            station_id (int | None): The station, for ``station_prices``
                (required there, an error elsewhere).
            brand (str | None): For ``stations``: brand id or name.
            station_type (str | None): For ``stations``: station-type id or
                name.
            district (str | None): For ``stations``: district id or name.
            municipalities (Any): For ``stations``: municipality ids or names,
                comma-separated. The file does not record the filters, so give
                the same ones at every run.

        Returns:
            str: A status line with the number of rows added or revised.

        Raises:
            ValueError: For ``station_prices`` without ``--station-id``, and
                for ``--station-id`` or a filter of ``stations`` with another
                dataset.
        """
        kwargs: dict[str, Any] = {"fuels": fuels, "tidy": bool(tidy)}
        name = dataset.replace("-", "_")
        filters = {
            "brand": brand,
            "station_type": station_type,
            "district": district,
            "municipalities": municipalities,
        }
        given = [option for option, value in filters.items() if value is not None]
        if given and name != "stations":
            flag = given[0].replace("_", "-")
            msg = f"--{flag} is an option of stations, not {dataset}"
            raise ValueError(msg)
        if station_id is not None and name != "station_prices":
            msg = f"--station-id is an option of station_prices, not {dataset}"
            raise ValueError(msg)
        if name == "stations":
            kwargs |= filters
        elif name == "daily_averages":
            kwargs["start"] = as_text(start)
            kwargs["end"] = as_text(end)
        elif name == "station_prices":
            # One station's board: it takes the station id, not fuels.
            if station_id is None:
                msg = "update-csv --dataset station_prices needs --station-id"
                raise ValueError(msg)
            kwargs = {"station_id": station_id, "tidy": bool(tidy)}
        path = self._resolve_out(path)
        changed = self._dgeg.update_csv(path, dataset, **kwargs)
        return f"Wrote {len(changed):,} new/revised rows -> {path}"


def main() -> None:
    """
    This function runs the Fire-generated command-line interface.

    Expected errors (unknown name, API error, network failure) print a one-line
    ``Error: ...`` message and exit with code 1; the traceback still goes to the
    log (shown with ``--log-level DEBUG``, always written to ``--log-file``).
    A bare ``--tidy`` is pinned to ``True``, so it works in any position.
    """
    run(
        _Cli,
        name="dgeg-fuel",
        logger=_log,
        expected=(ValueError, DGEGError, requests.RequestException),
        bool_flags=("tidy",),
    )


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so Portuguese text (``Gasóleo``) piped to another program or
    redirected to a file arrives garbled or fails to encode. An interactive
    console is left alone: Python already writes Unicode to it. The original
    streams are changed, as colorama (imported with colorlog) wraps
    ``sys.stdout`` on Windows and writes through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``dgeg-fuel`` console script (and ``python -m dgeg_fuel``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0
    after Fire has printed its output. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
