"""
This module holds pure helpers that read the DGEG API's answers; no HTTP.

They fold names for matching, parse Portuguese price text ("1,959 €",
"2,149 €/litro") to floats, normalise filter arguments and dates, build the
price board of a :class:`~dgeg_fuel.models.Station` and tell an error envelope
from a "nothing found" one. The column maps rename the API's Portuguese field
names to snake_case English.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For default date ranges and date parsing
import re  # For splitting price text into number and unit
import unicodedata  # For stripping accents when matching names
from collections.abc import Iterable  # For telling a collection from one value
from typing import TYPE_CHECKING, Any  # For type-checking imports and loose series

import pandas as pd  # For the price columns and boards

if TYPE_CHECKING:
    from dgeg_fuel.models import Station  # For the station record a board is built from

# The API's "nothing found" messages all start with this word.
_NO_RESULT = "nenhum"

# "1,959 €", "2,149 €/litro", "3,124 €/kg": a number, the euro sign, an
# optional "/unit".
_PRICE = re.compile(r"^\s*(?P<num>-?[\d.,]+)\s*€?\s*(?:/\s*(?P<unit>\S+))?\s*$")

# Column renames from the API's Portuguese field names to snake_case English.
_STATION_COLUMNS = {
    "Id": "station_id",
    "Nome": "name",
    "Marca": "brand",
    "TipoPosto": "station_type",
    "Combustivel": "fuel",
    "Preco": "price",
    "DataAtualizacao": "updated_at",
    "Distrito": "district",
    "Municipio": "municipality",
    "Morada": "address",
    "Localidade": "locality",
    "CodPostal": "postal_code",
    "Latitude": "latitude",
    "Longitude": "longitude",
}
_PMD_COLUMNS = {
    "Data": "date",
    "TipoCombustivel": "fuel",
    "UnidadeMedida": "unit",
    "NumPostos": "num_stations",
    "PrecoMedio": "mean_price",
    "PrecoMedioSDesc": "mean_price_before_discount",
    # A standard deviation up to 27 September 2021 only, and DGEG does not say
    # what the figure is (see DGEGFuel.daily_averages).
    "DescPadrao": "price_std",
    "PrecoMin": "min_price",
    "PrecoMax": "max_price",
    "PrecoMedioC4": "mean_price_4dp",
}
# Every PMD column that holds a price as text ("2,155 €").
_PMD_PRICES = [
    "mean_price",
    "mean_price_before_discount",
    "price_std",
    "min_price",
    "max_price",
    "mean_price_4dp",
]


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #
def _normalise(text: str) -> str:
    """
    This function folds a name for matching: it strips accents, casefolds and collapses spaces.

    Args:
        text (str): A catalogue name or a user-supplied name.

    Returns:
        str: The folded form, so ``"GASOLEO  simples"`` equals ``"Gasóleo simples"``.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.casefold().split())


def _parse_price(text: object) -> tuple[float | None, str | None]:
    """
    This function splits a Portuguese price string into a float in euros and its unit.

    The API writes prices with a decimal comma and a euro sign, sometimes with a
    unit: ``"1,959 €"``, ``"2,149 €/litro"``, ``"3,124 €/kg"``. A dot is read as
    a thousands separator only when a comma is also present.

    Args:
        text (object): The raw value (normally a string; anything else, or text
            that is not a price, yields ``(None, None)``).

    Returns:
        tuple[float | None, str | None]: The price and the unit after the slash
        (``None`` when the text has none).
    """
    if not isinstance(text, str):
        return None, None
    found = _PRICE.match(text)
    if not found:
        return None, None
    number = found.group("num")
    if "," in number:
        number = number.replace(".", "").replace(",", ".")
    try:
        value = float(number)
    except ValueError:
        return None, found.group("unit")
    return value, found.group("unit")


def _price_column(series: pd.Series[Any]) -> pd.Series[float]:
    """
    This function parses a column of price strings to floats (missing where unparseable).

    Args:
        series (pd.Series[Any]): Raw price strings.

    Returns:
        pd.Series[float]: The prices in euros.
    """
    return pd.to_numeric(series.map(lambda v: _parse_price(v)[0]), errors="coerce")


def _mask_placeholders(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function turns the zeros the API sends for unpublished averages into missing values.

    On some days (such as 4 to 22 September 2015) a mean, minimum or maximum
    is ``"0,000 €"`` although other figures are there. No fuel has a price of
    zero, so those are missing. ``price_std`` can be zero, for some fuels on every
    day; it is missing only where the minimum and the maximum are missing too.

    Args:
        frame (pd.DataFrame): Daily averages with the :data:`_PMD_PRICES`
            columns parsed to floats.

    Returns:
        pd.DataFrame: A copy with NaN in place of the placeholders.
    """
    out = frame.copy()
    for col in _PMD_PRICES:
        if col != "price_std":
            out[col] = out[col].mask(out[col] == 0)
    no_range = out["min_price"].isna() & out["max_price"].isna()
    out["price_std"] = out["price_std"].mask((out["price_std"] == 0) & no_range)
    return out


def _as_list(values: object) -> list[object]:
    """
    This function turns a scalar, a comma-separated string or an iterable into a flat list.

    Fire hands ``--fuels 3201,2101`` over as a tuple and ``--fuels "Gasóleo
    simples"`` as a string, so both shapes must be accepted. In Python the
    values may also come in a pandas Series or Index, a NumPy array, a set, a
    generator or the keys of a dict.

    Args:
        values (object): ``None``, an int, a string (possibly comma-separated),
            or an iterable of those.

    Returns:
        list[object]: The individual values, with blank strings dropped.
    """
    if values is None:
        return []
    if isinstance(values, str):
        return [v.strip() for v in values.split(",") if v.strip()]
    # Bytes would fall apart into numbers, and so into ids.
    if isinstance(values, Iterable) and not isinstance(values, bytes):
        return [item for v in values for item in _as_list(v)]
    return [values]


def _to_date(value: str | dt.date | None, default: dt.date) -> dt.date:
    """
    This function parses an ISO date string (or passes a date through), with a default.

    Args:
        value (str | dt.date | None): ``"YYYY-MM-DD"``, a date, or ``None``.
        default (dt.date): Returned when ``value`` is ``None``.

    Returns:
        dt.date: The date.

    Raises:
        ValueError: If the string is not an ISO date.
    """
    if value is None:
        return default
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        msg = f"Not an ISO date (YYYY-MM-DD): {value!r}"
        raise ValueError(msg) from exc


def _prices_frame(info: Station) -> pd.DataFrame:
    """
    This function builds the price-board frame of a :class:`Station`.

    Args:
        info (Station): A station read with :meth:`DGEGFuel.station`.

    Returns:
        pd.DataFrame: Columns ``station_id``, ``fuel``, ``price`` (EUR),
        ``price_unit`` and ``updated_at``.
    """
    frame = pd.DataFrame(
        info.prices, columns=["fuel", "price", "price_unit", "updated_at"]
    )
    frame["price"] = pd.to_numeric(frame["price"], errors="coerce")
    frame["updated_at"] = pd.to_datetime(frame["updated_at"])
    frame.insert(0, "station_id", info.id)
    return frame


def _is_error(payload: dict[str, Any]) -> bool:
    """
    This function tells whether an API envelope reports an error.

    ``status: true`` is an answer, and so is ``status: false`` with a
    "Nenhum ..." message (nothing matched); any other ``status: false`` is an
    error.

    Args:
        payload (dict[str, Any]): The decoded ``{"status", "mensagem",
            "resultado"}`` envelope.

    Returns:
        bool: True for an error envelope.
    """
    if payload.get("status") is True:
        return False
    message = str(payload.get("mensagem") or "")
    return not message.casefold().startswith(_NO_RESULT)
