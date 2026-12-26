"""
This module holds helpers for incremental updates of a stored extract; no HTTP.

:meth:`dgeg_fuel.DGEGFuel.new_observations` uses them to find the key
columns of a dataset, read a stored CSV back with the right dtypes and pick
the new and revised rows. :meth:`dgeg_fuel.DGEGFuel.update_csv` hands the
update of a stored CSV to wrapkit's ``update_frame`` (:func:`_update_csv`),
which also writes the file with reproducible bytes.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the days an update asks for
from pathlib import Path  # For the type of a stored extract's path
from typing import Any  # For loose series types

import pandas as pd  # For the frames compared and merged
from wrapkit.incremental import update_frame  # For the shared CSV update
from wrapkit.log import package_logger  # For the package logger

from dgeg_fuel.frames import _PMD_MEASURES  # For the daily-average measures

_log = package_logger("dgeg_fuel")

# Datasets with a time key, which update_csv / new_observations can upsert.
_UPDATABLE = ("daily_averages", "stations", "station_prices")

# Value-like columns: compared for revisions, never part of the row key.
_VALUE_COLUMNS = frozenset({"value", "unit", "price", "price_unit", *_PMD_MEASURES})
# Station attributes carried along with a price but not identifying it.
_ATTRIBUTE_COLUMNS = frozenset(
    {
        "name",
        "brand",
        "station_type",
        "district",
        "municipality",
        "address",
        "locality",
        "postal_code",
        "latitude",
        "longitude",
    }
)
# Time columns of a key: parsed back to datetimes and sorted last.
_TIME_COLUMNS = ("date", "updated_at")
# How far before the last stored day an update of the daily averages starts, so
# that recent revisions are seen.
_LOOKBACK = dt.timedelta(days=30)


def _key_columns(frame: pd.DataFrame) -> list[str]:
    """
    This function returns the columns that identify a row of an updatable dataset.

    Everything that is not a value or unit column nor a station attribute:
    ``date, fuel`` (daily averages), ``station_id, fuel, updated_at`` (station
    prices), or the dimension columns plus ``date`` in the tidy shape.

    Args:
        frame (pd.DataFrame): A fetched frame.

    Returns:
        list[str]: The key columns, in frame order.
    """
    return [
        str(c)
        for c in frame.columns
        if c not in _VALUE_COLUMNS and c not in _ATTRIBUTE_COLUMNS
    ]


def _sort_order(key: list[str]) -> list[str]:
    """
    This function orders key columns for sorting: dimensions first, time last.

    Args:
        key (list[str]): The key columns.

    Returns:
        list[str]: The same columns with ``date``/``updated_at`` at the end.
    """
    return [c for c in key if c not in _TIME_COLUMNS] + [
        c for c in key if c in _TIME_COLUMNS
    ]


def _key_as_text(frame: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    """
    This function copies ``frame`` with its key in a comparable form.

    Time keys become ``datetime64[ns]``; the others become text, so an id read
    back from a CSV as an integer still matches the fresh value.

    Args:
        frame (pd.DataFrame): The frame to normalise.
        key (list[str]): The key columns.

    Returns:
        pd.DataFrame: A normalised copy.
    """
    out = frame.copy()
    for col in key:
        if col in _TIME_COLUMNS:
            out[col] = pd.to_datetime(out[col]).astype("datetime64[ns]")
        else:
            out[col] = out[col].astype(str)
    return out


def _stored_spans(
    existing: pd.DataFrame | str | Path,
) -> dict[str, tuple[dt.date, dt.date]]:
    """
    This function reads the first and last day that stored daily averages hold of each fuel.

    Args:
        existing (pd.DataFrame | str | Path): The prior extract, in either
            shape, or a CSV path.

    Returns:
        dict[str, tuple[dt.date, dt.date]]: Fuel name to first and last day;
        empty for a missing file, one without rows and one without ``date``
        and ``fuel`` columns.
    """
    if isinstance(existing, pd.DataFrame):
        stored = existing
    else:
        path = Path(existing)
        if not path.exists() or not path.stat().st_size:
            return {}
        stored = pd.read_csv(path, dtype=str)
    if not {"date", "fuel"} <= set(stored.columns):
        return {}
    days = pd.to_datetime(stored["date"], format="ISO8601", errors="coerce")
    spans = days.groupby(stored["fuel"].astype(str)).agg(["min", "max"]).dropna()
    return {
        str(fuel): (first.date(), last.date())
        for fuel, first, last in spans.itertuples()
    }


def _update_start(spans: dict[str, tuple[dt.date, dt.date]], end: dt.date) -> dt.date:
    """
    This function returns the first day an update of the daily averages asks for.

    That is 30 days before the last stored day (or before ``end``, if that is
    earlier), so a pause between two updates leaves no hole, but not before the
    file's first day.

    Args:
        spans (dict[str, tuple[dt.date, dt.date]]): What
            :func:`_stored_spans` returned; not empty.
        end (dt.date): The last day asked for.

    Returns:
        dt.date: The first day.
    """
    first = min(day for day, _ in spans.values())
    start = min(end, max(day for _, day in spans.values())) - _LOOKBACK
    # An end before the file extends the file backwards.
    return start if end < first else max(start, first)


def _gaps(
    fuels: set[str], spans: dict[str, tuple[dt.date, dt.date]], start: dt.date
) -> dict[str, dt.date]:
    """
    This function finds the fuels that lack days before ``start`` in the stored averages.

    Args:
        fuels (set[str]): The fuels to check.
        spans (dict[str, tuple[dt.date, dt.date]]): What
            :func:`_stored_spans` returned; not empty.
        start (dt.date): The first day fetched.

    Returns:
        dict[str, dt.date]: Fuel name to its first missing day: the file's
        first day for a fuel the file does not hold, otherwise the day after
        the fuel's last one. Fuels without a gap are left out.
    """
    begin = min(first for first, _ in spans.values())
    day = dt.timedelta(days=1)
    since = {f: spans[f][1] + day if f in spans else begin for f in sorted(fuels)}
    return {fuel: first for fuel, first in since.items() if first < start}


def _gap_text(gaps: dict[str, dt.date]) -> str:
    """
    This function writes the fuels of :func:`_gaps` for a message.

    Args:
        gaps (dict[str, dt.date]): Fuel name to first missing day.

    Returns:
        str: For example ``"Gasóleo simples (from 2026-01-01)"``.
    """
    return ", ".join(f"{fuel} (from {day})" for fuel, day in gaps.items())


def _read_existing(
    existing: pd.DataFrame | str | Path, fresh: pd.DataFrame, key: list[str]
) -> pd.DataFrame:
    """
    This function loads a prior extract (frame or CSV path) in a form comparable to ``fresh``.

    Key columns are read as text and normalised by :func:`_key_as_text`; the
    other columns get the dtypes of ``fresh`` (numbers, datetimes, strings),
    which a CSV round-trip loses.

    Args:
        existing (pd.DataFrame | str | Path): The prior extract or a CSV path.
        fresh (pd.DataFrame): The fresh pull (gives the dtypes).
        key (list[str]): The key columns.

    Returns:
        pd.DataFrame: A normalised copy; empty with ``fresh``'s columns when
        the file is missing.

    Raises:
        ValueError: If ``existing`` is in the other shape than ``fresh`` (a
            default extract updated with ``tidy=True``, or the reverse): the
            keys of one shape are not columns of the other.
    """
    if isinstance(existing, (str, Path)):
        path = Path(existing)
        if not path.exists():
            return fresh.iloc[0:0].copy()
        frame = pd.read_csv(path, dtype=dict.fromkeys(key, str))
        source = str(path)
    else:
        frame = existing.copy()
        source = "the existing extract"
    # Only the tidy shape has a ``value`` column.
    stored_tidy = "value" in frame.columns
    if len(frame.columns) and stored_tidy != ("value" in fresh.columns):
        shape = "tidy" if stored_tidy else "default"
        flag = "with" if stored_tidy else "without"
        msg = f"{source} holds a {shape} extract; update it {flag} tidy=True"
        raise ValueError(msg)
    for col in fresh.columns:
        if col not in frame.columns or col in key:
            continue
        if pd.api.types.is_datetime64_any_dtype(fresh[col]):
            frame[col] = pd.to_datetime(frame[col]).astype("datetime64[ns]")
        elif pd.api.types.is_numeric_dtype(fresh[col]):
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        elif isinstance(fresh[col].dtype, pd.StringDtype):
            frame[col] = frame[col].astype(pd.StringDtype())
    return _key_as_text(frame, [c for c in key if c in frame.columns])


def _same(a: pd.Series[Any], b: pd.Series[Any]) -> pd.Series[bool]:
    """
    This function compares two aligned columns; two missing values count as equal.

    Args:
        a (pd.Series[Any]): Fresh values.
        b (pd.Series[Any]): Stored values.

    Returns:
        pd.Series[bool]: True where the values match (or both are missing).
    """
    if pd.api.types.is_numeric_dtype(a) or pd.api.types.is_numeric_dtype(b):
        a = pd.to_numeric(a, errors="coerce")
        b = pd.to_numeric(b, errors="coerce")
    else:
        a = a.astype(pd.StringDtype())
        b = b.astype(pd.StringDtype())
    both_missing = a.isna() & b.isna()
    return (a == b).fillna(value=False).astype(bool) | both_missing


def _select_new(
    fresh: pd.DataFrame,
    existing: pd.DataFrame,
    key: list[str],
    *,
    include_revisions: bool = True,
) -> pd.DataFrame:
    """
    This function returns the rows of ``fresh`` that are new (or revised) versus ``existing``.

    Args:
        fresh (pd.DataFrame): The fresh pull.
        existing (pd.DataFrame): The prior extract, normalised by
            :func:`_read_existing`.
        key (list[str]): The key columns.
        include_revisions (bool): Also select rows whose values changed.

    Returns:
        pd.DataFrame: The subset of ``fresh`` to add or upsert.
    """
    if existing.empty or fresh.empty:
        return fresh.reset_index(drop=True)
    values = [c for c in fresh.columns if c in _VALUE_COLUMNS and c in existing.columns]
    prior = existing[[*key, *values]].drop_duplicates(subset=key, keep="last")
    prior = prior.rename(columns={c: f"_prev_{c}" for c in values})
    merged = _key_as_text(fresh[[*key, *values]], key).merge(
        prior, on=key, how="left", indicator=True
    )
    selected = merged["_merge"] == "left_only"
    if include_revisions:
        stored = ~selected
        for col in values:
            selected |= stored & ~_same(merged[col], merged[f"_prev_{col}"])
    return fresh[selected.to_numpy()].reset_index(drop=True)


def _update_csv(path: Path, fresh: pd.DataFrame) -> pd.DataFrame:
    """
    This function creates or upserts a CSV extract from a fresh pull with wrapkit's ``update_frame``.

    A row is keyed by :func:`_key_columns` and revised when one of its value
    or unit columns changed (station attributes never count). Rows are
    sorted by the key with the time columns last, and the file is written
    with the same bytes on every run. A stored file with other columns, such
    as one in the other shape (tidy or not), raises
    ``wrapkit.incremental.SchemaChangeError`` and is left untouched.

    Args:
        path (Path): The CSV to create or update.
        fresh (pd.DataFrame): The freshly fetched frame.

    Returns:
        pd.DataFrame: The new or revised rows (all of ``fresh`` on the first
        run); empty when the file was already up to date.
    """
    key = _key_columns(fresh)
    times = [
        c
        for c in fresh.columns
        if c in _TIME_COLUMNS or pd.api.types.is_datetime64_any_dtype(fresh[c])
    ]
    # Stored values get fresh's numeric dtypes back, as _read_existing does.
    numbers = [
        c
        for c in fresh.columns
        if c not in key and c not in times and pd.api.types.is_numeric_dtype(fresh[c])
    ]
    result = update_frame(
        path,
        fresh,
        key,
        _sort_order(key),
        value_cols=[c for c in fresh.columns if c in _VALUE_COLUMNS],
        number_cols=numbers,
        date_cols=times,
    )
    if result.created:
        _log.info("Created %s with %d rows", path, result.rows)
    elif not result.written:
        _log.info("%s is already up to date", path)
    else:
        _log.info(
            "Upserted %d new/revised rows into %s (%d rows total)",
            len(result.changes),
            path,
            result.rows,
        )
    return result.changes
