"""
This module handles tidy output, polars conversion and the Excel writer; no HTTP.

``tidy=True`` reshapes station prices and daily averages into the long shape
shared with the author's other API wrappers (through :func:`wrapkit.frames.tidy_frame`),
and ``as_polars=True`` converts a result to polars.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import os  # For telling Windows apart when a folder is made
import secrets  # For a folder name that is not in use
import shutil  # For the mode of a replaced file and removing that folder
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For loose series types
    Literal,  # For the ``as_polars`` overloads
    overload,  # For the pandas or polars return types
)

import pandas as pd  # For the frames this module reshapes

# Shared plumbing of the author's API wrappers: the tidy shape, polars conversion.
from wrapkit.frames import as_polars as _to_polars  # For polars frames; name is a kwarg
from wrapkit.frames import tidy_frame  # For the tidy shape shared by the wrappers

from dgeg_fuel.parsing import _PMD_PRICES  # For the PMD price columns

if TYPE_CHECKING:
    from collections.abc import Callable  # For the type of a writing function
    from pathlib import Path  # For the output paths

    # polars is an optional extra; only its type is needed at check time.
    import polars as pl  # For the polars return types

# Measures of the daily averages, in output order, for the tidy ``variable``.
_PMD_MEASURES = ["num_stations", *_PMD_PRICES]

# Rows of an Excel sheet, the header included.
_EXCEL_ROWS = 1_048_576


def _tidy_unit(unit: pd.Series[Any]) -> pd.Series[Any]:
    """
    This function turns a per-unit label (``litro``, ``kg``) into a price unit (``EUR/litro``).

    Args:
        unit (pd.Series[Any]): The unit each price is quoted per.

    Returns:
        pd.Series[Any]: ``EUR/<unit>`` strings, ``<NA>`` where the unit is
        missing.
    """
    text = unit.astype(pd.StringDtype())
    return ("EUR/" + text).astype(pd.StringDtype())


def _tidy_prices(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function converts a station-price frame to the tidy shape shared by the wrappers.

    The shape is ``date`` (the price's ``updated_at``, local Portuguese time
    as the API gives it, tz-naive), ``station_id`` and ``fuel`` (strings),
    ``value`` (EUR, ``float64``) and ``unit`` (``EUR/<unit>``). Rows are
    sorted by ``station_id``, ``fuel``, then ``date``.

    Args:
        frame (pd.DataFrame): Output of :meth:`DGEGFuel.stations` or
            :meth:`DGEGFuel.station_prices`.

    Returns:
        pd.DataFrame: Exactly ``date, station_id, fuel, value, unit``.
    """
    long = pd.DataFrame(
        {
            "date": frame["updated_at"],
            "station_id": frame["station_id"],
            "fuel": frame["fuel"],
            "value": frame["price"],
            "unit": _tidy_unit(frame["price_unit"]),
        },
    )
    # wrapkit applies the shared column order, dtypes and sort.
    return tidy_frame(long, ["station_id", "fuel"])


def _tidy_daily(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function converts the daily-average frame to the tidy shape shared by the wrappers.

    One call returns several measures per day and fuel, so they are melted
    into a ``variable`` column: ``date``, ``fuel``, ``variable``, ``value``
    (``float64``) and ``unit`` (``EUR/<unit>`` for the prices, ``<NA>`` for
    ``num_stations``). Rows are sorted by ``fuel``, ``variable``, then
    ``date``.

    Args:
        frame (pd.DataFrame): Output of :meth:`DGEGFuel.daily_averages`.

    Returns:
        pd.DataFrame: Exactly ``date, fuel, variable, value, unit``.
    """
    long = frame.melt(
        id_vars=["date", "fuel", "unit"],
        value_vars=_PMD_MEASURES,
        var_name="variable",
        value_name="value",
    )
    long["unit"] = _tidy_unit(long["unit"]).mask(long["variable"] == "num_stations")
    # wrapkit applies the shared column order, dtypes and sort; ``variable`` is
    # a dimension here, so it is kept.
    return tidy_frame(long, ["fuel", "variable"])


@overload
def _finish(frame: pd.DataFrame, *, as_polars: Literal[False]) -> pd.DataFrame: ...


@overload
def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame: ...


def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame:
    """
    This function returns ``frame``, converted to polars when asked.

    Args:
        frame (pd.DataFrame): The result.
        as_polars (bool): Convert to a ``polars.DataFrame``.

    Returns:
        pd.DataFrame | pl.DataFrame: The frame, as pandas or polars.
    """
    # wrapkit imports polars (an optional extra) only when asked.
    return _to_polars(frame, "dgeg-fuel-api") if as_polars else frame


def _write_whole(path: Path, write: Callable[[Path], object]) -> None:
    """
    This function lets ``write`` make a temporary file and moves it over ``path`` once it is complete.

    A write that fails halfway (a full disk, a value the format refuses) so
    leaves an earlier file of that name as it was. The temporary file lies in
    a folder of its own next to ``path`` and has the same name, from which
    pandas infers a compression. A device or a pipe, such as ``/dev/stdout``, is
    written directly, and a link stays a link: the file it points to is
    replaced. A file that is replaced keeps its mode, and one that is read-only
    or locked is refused, as by a write in place.

    The folder is not made with ``tempfile``. On Windows, from Python 3.12.4
    on, such a folder is private, and a file moved out of it stays closed to
    other accounts; where new files are refused, ``tempfile`` tries one name
    after the other there without end.

    Args:
        path (Path): The destination.
        write (Callable[[Path], object]): Writes the file to the path it is
            given.

    Raises:
        OSError: If the folder of ``path`` does not exist, with the message
            pandas gives for it, or if it refuses new files. Also if ``path``
            may not be written.
    """
    if path.exists() and not path.is_file():
        write(path)
        return
    if not path.parent.is_dir():
        msg = f"Cannot save file into a non-existent directory: '{path.parent}'"
        raise OSError(msg)
    target = path.resolve()
    existed = target.exists()
    if existed:
        # A read-only or locked file is refused here, as by a write in place.
        with target.open("ab"):
            pass
    folder = target.with_name(f".dgeg-fuel-{secrets.token_hex(8)}")
    # On Windows the mode 0o700 would make the folder private, as tempfile does.
    folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    try:
        part = folder / path.name
        write(part)
        if existed:
            shutil.copymode(target, part)
        part.replace(target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _write_excel(frame: pd.DataFrame, path: Path) -> None:
    """
    This function writes ``frame`` to an ``.xlsx`` workbook, keeping formula-like text as text.

    The data comes from a third party, and openpyxl stores any string that
    starts with ``=`` as a formula, as does xlsxwriter, which pandas would pick
    instead when it is installed; a value such as ``=HYPERLINK(...)`` would then
    run when the workbook is opened. The engine is fixed to openpyxl, a
    dependency, and every cell it marked as a formula, header row included, is
    turned back into the text it came from. The sheet keeps pandas' default
    name, ``Sheet1``, and the index stays out.

    Args:
        frame (pd.DataFrame): The dataset to write.
        path (Path): The destination ``.xlsx`` path.

    Raises:
        ValueError: If the extension is not one pandas writes with openpyxl
            (``.xlsx``, ``.xlsm``), with pandas' own message; a fixed engine
            would otherwise write a workbook under a ``.xls`` or ``.csv`` name.
            Also if ``frame`` has more rows than a sheet holds.
    """
    if path.suffix not in {".xlsx", ".xlsm"}:
        msg = f"No engine for filetype: '{path.suffix.removeprefix('.')}'"
        raise ValueError(msg)
    if len(frame) >= _EXCEL_ROWS:
        msg = (
            f"An Excel sheet holds {_EXCEL_ROWS - 1} rows below its header, got "
            f"{len(frame)}; use to_csv or to_parquet"
        )
        raise ValueError(msg)

    def write(part: Path) -> None:
        with pd.ExcelWriter(part, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="Sheet1")
            for row in writer.sheets["Sheet1"].iter_rows():
                for cell in row:
                    if cell.data_type == "f":
                        cell.data_type = "s"

    _write_whole(path, write)
