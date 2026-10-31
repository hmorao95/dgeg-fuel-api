"""
Client and helpers for the Portuguese DGEG fuel-price portal.

The Direção-Geral de Energia e Geologia (DGEG) runs
`precoscombustiveis.dgeg.gov.pt <https://precoscombustiveis.dgeg.gov.pt/>`_,
where every fuel station in mainland Portugal must report its retail prices. The
site is backed by a public, keyless JSON API under ``/api/PrecoComb``. Every
endpoint answers a GET with the same envelope::

    {"status": true, "mensagem": "sucesso", "resultado": <payload>, "token": null}

When nothing matches, ``status`` is ``false`` and ``mensagem`` starts with
"Nenhum" ("Nenhum preço encontrado.", "Nenhum posto encontrado."). Prices come
back as Portuguese-formatted text ("1,959 €", "2,149 €/litro") and the history
of daily national averages is paged by date. This module hides all of that
behind a small, typed client. Concretely, :class:`DGEGFuel`:

  * reads the catalogues of fuel types, brands, station types, districts and
    municipalities (:meth:`~DGEGFuel.fuel_types` and friends),
  * searches stations and their current prices (:meth:`~DGEGFuel.stations`),
    paging through every match and parsing prices to floats in euros,
  * reads one station's details and price board (:meth:`~DGEGFuel.station`,
    :meth:`~DGEGFuel.station_prices`),
  * downloads the daily national average prices (:meth:`~DGEGFuel.daily_averages`),
    available from 2008-11-18 onwards,
  * accepts names as well as ids in every filter (``fuels=["Gasóleo simples"]``),
    matched case- and accent-insensitively against the catalogues,
  * exports straight to CSV/Excel/Parquet/JSON (:meth:`~DGEGFuel.to_csv` and
    friends), and optionally caches raw responses on disk and throttles requests,
  * keeps a CSV current with incremental upserts (:meth:`~DGEGFuel.update_csv`,
    :meth:`~DGEGFuel.new_observations`),
  * optionally returns the tidy shape shared with the author's other API
    wrappers (``tidy=True``) or a polars frame (``as_polars=True``).

Example:
    >>> from dgeg_fuel import DGEGFuel
    >>> dgeg = DGEGFuel()
    >>> dgeg.fuel_types()
    >>> dgeg.stations(fuels="Gasóleo simples", municipalities="Oeiras")
    >>> dgeg.daily_averages(["Gasolina simples 95"], start="2024-01-01")

Command line:
    dgeg-fuel fuel-types
    dgeg-fuel stations --fuels "Gasóleo simples" --municipalities Oeiras
    dgeg-fuel daily-averages --fuels 3201,2101 --start 2024-01-01 --out pmd.csv
"""

from __future__ import annotations  # Enables modern (PEP 604 / postponed) annotations.

import datetime as dt  # Default date ranges and date parsing.
import hashlib  # Derives the on-disk cache filename from the request signature.
import json  # Serialises the cache key and cached payloads.
import logging  # Reports requests, cache hits, retries and progress.
import re  # Splits price text into number and unit.
import sys  # Writes clean CLI error messages to stderr.
import time  # Cache freshness, throttling and retry back-off.
import unicodedata  # Strips accents when matching names against the catalogues.
from dataclasses import dataclass, field  # The Station record.
from pathlib import Path  # Cross-platform filesystem paths for the cache/outputs.
from typing import TYPE_CHECKING, Any, Literal, overload  # Typing helpers.

import pandas as pd  # The core tabular data type used throughout the module.
import requests  # HTTP client for the DGEG API.

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    # polars is an optional extra; only its type is needed at check time.
    import polars as pl

# Only the public surface is exported; helpers and the CLI facade stay private.
__all__ = ["EARLIEST_DAILY_AVERAGE", "DGEGError", "DGEGFuel", "Station"]

# Every endpoint lives under this prefix.
_BASE_URL = "https://precoscombustiveis.dgeg.gov.pt/api/PrecoComb/"

# The portal serves browsers; a browser-like User-Agent is accepted everywhere.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 dgeg-fuel-api/0.1"
)

# Rows per station-search page. The API accepts at least 5000; 1000 keeps each
# response small while a national search still needs only ~15 pages.
_STATION_PAGE = 1000

# Dates per page of daily averages. The PMD endpoint pages by *date*, not by row:
# a page of N holds N dates times the number of fuels requested.
_PMD_PAGE = 500

# A polite default: the portal publishes no rate limit.
_DEFAULT_RPS = 2.0

# The API's "nothing found" messages all start with this word.
_NO_RESULT = "nenhum"

# Earliest date in the daily-average history (found by probing the API).
EARLIEST_DAILY_AVERAGE = dt.date(2008, 11, 18)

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

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI, see ``_configure_logging``)
# attaches a handler, e.g. ``logging.getLogger("dgeg_fuel").setLevel("DEBUG")``.
_log = logging.getLogger("dgeg_fuel")
_log.addHandler(logging.NullHandler())

# Levels accepted by the CLI's ``--log-level`` flag.
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_dgeg_fuel_cli_handler"


def _loggable(params: Mapping[str, str]) -> str:
    """
    Render request parameters for a log line, leaving out empty filters.

    The client sends every filter, blank when unused (``idMarca=``); dropping
    those keeps the line short. The API takes no key, so nothing is secret.

    Args:
        params (Mapping[str, str]): Query parameters, already as strings.

    Returns:
        str: ``name=value`` pairs joined by ``&``.
    """
    return "&".join(f"{k}={v}" for k, v in params.items() if v)


class DGEGError(RuntimeError):
    """
    Raised when the DGEG API answers with an error or an unexpected shape.

    This covers HTTP errors, non-JSON answers (the portal redirects unknown paths
    to an HTML page), JSON without the usual envelope, and an envelope whose
    ``status`` is ``false`` for a reason other than "nothing found".
    """


@dataclass(frozen=True)
class Station:
    """
    One fuel station's details, as reported by ``GetDadosPosto``.

    Attributes:
        id (int): The station id (as in :meth:`DGEGFuel.stations`).
        name (str): Station name.
        brand (str | None): Brand, e.g. ``"GALP"``.
        usage (str | None): ``"Pública"`` (public) or a restricted use.
        station_type (str | None): Motorway, hypermarket or other.
        district (str | None): District name.
        municipality (str | None): Municipality name.
        address (str | None): Street address.
        locality (str | None): Town or parish.
        postal_code (str | None): Portuguese postal code (``NNNN-NNN``).
        latitude (float | None): WGS84 latitude.
        longitude (float | None): WGS84 longitude.
        direction (str | None): Carriageway direction (motorway stations).
        opening_hours (dict[str, str | None]): Hours for ``weekdays``,
            ``saturday``, ``sunday`` and ``holiday``.
        services (list[str]): On-site services (car wash, shop, ...).
        payment_methods (list[str]): Accepted payment methods.
        prices (list[dict[str, Any]]): One dict per fuel with ``fuel``,
            ``price`` (float, EUR), ``price_unit`` and ``updated_at``.
        other_services (str | None): Free-text extra services.
        notes (str | None): Free-text remarks (``None`` when the API sends "-").
    """

    id: int
    name: str
    brand: str | None = None
    usage: str | None = None
    station_type: str | None = None
    district: str | None = None
    municipality: str | None = None
    address: str | None = None
    locality: str | None = None
    postal_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    direction: str | None = None
    opening_hours: dict[str, str | None] = field(default_factory=dict)
    services: list[str] = field(default_factory=list)
    payment_methods: list[str] = field(default_factory=list)
    prices: list[dict[str, Any]] = field(default_factory=list)
    other_services: str | None = None
    notes: str | None = None


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #
def _normalise(text: str) -> str:
    """
    Fold a name for matching: strip accents, casefold and collapse spaces.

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
    Split a Portuguese price string into a float in euros and its unit.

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
    Parse a column of price strings to floats (missing where unparseable).

    Args:
        series (pd.Series[Any]): Raw price strings.

    Returns:
        pd.Series[float]: The prices in euros.
    """
    return pd.to_numeric(series.map(lambda v: _parse_price(v)[0]), errors="coerce")


def _as_list(values: object) -> list[object]:
    """
    Turn a scalar, a comma-separated string or an iterable into a flat list.

    Fire hands ``--fuels 3201,2101`` over as a tuple and ``--fuels "Gasóleo
    simples"`` as a string, so both shapes must be accepted.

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
    if isinstance(values, (list, tuple, set, frozenset)):
        return [item for v in values for item in _as_list(v)]
    return [values]


def _to_date(value: str | dt.date | None, default: dt.date) -> dt.date:
    """
    Parse an ISO date string (or pass a date through), with a default.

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
    Build the price-board frame of a :class:`Station`.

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


def _cache_path(
    cache_dir: Path | None, endpoint: str, params: Mapping[str, str]
) -> Path | None:
    """
    Return the on-disk cache path for a request, or ``None`` when disabled.

    Args:
        cache_dir (Path | None): Cache directory, or ``None`` if caching is off.
        endpoint (str): The endpoint name, e.g. ``"PMD"``.
        params (Mapping[str, str]): The query parameters.

    Returns:
        Path | None: The cache file path, or ``None`` if caching is disabled.
    """
    if not cache_dir:
        return None
    blob = json.dumps([endpoint, sorted(params.items())], separators=(",", ":"))
    return cache_dir / f"{hashlib.sha256(blob.encode('utf-8')).hexdigest()}.json"


class DGEGFuel:
    """
    Client for the DGEG fuel-price API (``precoscombustiveis.dgeg.gov.pt``).

    The API needs no key. All requests go through :meth:`_request`, which
    throttles, retries server errors with exponential back-off, optionally
    caches raw answers on disk, and unwraps the API's
    ``{"status", "mensagem", "resultado"}`` envelope.

    Args:
        timeout (float): Per-request timeout in seconds.
        requests_per_second (float | None): Client-side throttle (cache hits are
            never throttled). Pass ``None`` to disable.
        cache_dir (str | Path | None): Directory for cached JSON answers, or
            ``None`` (the default) to disable caching.
        cache_ttl_hours (float): How long a cached answer stays fresh.
        max_retries (int): How often a 5xx answer is retried.
        backoff (float): First retry wait in seconds; doubles on each retry.
        session (requests.Session | None): Optional pre-configured session. A
            session the client creates gets a browser-like User-Agent.
    """

    def __init__(
        self,
        timeout: float = 30.0,
        requests_per_second: float | None = _DEFAULT_RPS,
        cache_dir: str | Path | None = None,
        cache_ttl_hours: float = 24.0,
        max_retries: int = 3,
        backoff: float = 1.0,
        session: requests.Session | None = None,
    ) -> None:
        """
        Initialise the client; performs no network access.

        Args:
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Network-request throttle.
            cache_dir (str | Path | None): Cache location, or ``None`` for none.
            cache_ttl_hours (float): Freshness window for cached answers.
            max_retries (int): Retries after a 5xx answer.
            backoff (float): Initial retry wait in seconds.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_ttl_seconds = cache_ttl_hours * 3600.0
        self.max_retries = max_retries
        self.backoff = backoff
        if session is None:
            session = requests.Session()
            # Set outright: a fresh session already carries python-requests/x.y.
            session.headers["User-Agent"] = _USER_AGENT
            session.headers["Accept"] = "application/json"
        self.session = session
        self._min_request_interval = (
            1.0 / requests_per_second if requests_per_second else 0.0
        )
        self._last_request_monotonic = 0.0
        # In-process memo of catalogue answers, used for name resolution.
        self._memo: dict[str, list[dict[str, Any]]] = {}

    # ------------------------------------------------------------------ #
    # HTTP + cache
    # ------------------------------------------------------------------ #
    def _throttle(self) -> None:
        """Sleep just enough to respect the requests-per-second cap."""
        if not self._min_request_interval:
            return
        wait = self._min_request_interval - (
            time.monotonic() - self._last_request_monotonic
        )
        if wait > 0:
            _log.debug("Throttling: sleeping %.3fs", wait)
            time.sleep(wait)
        self._last_request_monotonic = time.monotonic()

    def _get(self, endpoint: str, params: Mapping[str, str]) -> requests.Response:
        """
        Send one GET, retrying 5xx answers with exponential back-off.

        Redirects are not followed: the portal answers unknown paths with a 301
        to its HTML home page, which :meth:`_request` then reports as an error.

        Args:
            endpoint (str): The endpoint name, appended to the base URL.
            params (Mapping[str, str]): Query parameters.

        Returns:
            requests.Response: The last response (possibly still a 5xx).
        """
        for attempt in range(self.max_retries + 1):
            self._throttle()
            _log.debug("GET %s %s", endpoint, _loggable(params))
            started = time.monotonic()
            resp = self.session.get(
                _BASE_URL + endpoint,
                params=dict(params),
                timeout=self.timeout,
                allow_redirects=False,
            )
            _log.debug(
                "HTTP %s for %s in %.2fs",
                resp.status_code,
                endpoint,
                time.monotonic() - started,
            )
            if resp.status_code < 500 or attempt == self.max_retries:  # ruff: ignore[magic-value-comparison] - HTTP 5xx
                return resp
            wait = self.backoff * 2**attempt
            _log.warning(
                "HTTP %s for %s; retry %d of %d in %.1fs",
                resp.status_code,
                endpoint,
                attempt + 1,
                self.max_retries,
                wait,
            )
            time.sleep(wait)
        return resp  # pragma: no cover - the loop always returns

    def _request(
        self, endpoint: str, params: Mapping[str, object] | None = None
    ) -> Any:  # ruff: ignore[any-type] - the payload shape depends on the endpoint
        """
        GET an endpoint and unwrap the API's envelope.

        This is the single choke point for HTTP. It serves fresh cached answers,
        throttles and retries, and checks the answer:

          * HTML, a redirect or any non-JSON body raises :class:`DGEGError`;
          * JSON without the ``status`` envelope (e.g. ``{"Message": "The request
            is invalid."}`` on a malformed id) raises :class:`DGEGError`;
          * ``status: false`` with a "Nenhum ..." message means nothing matched
            and returns ``None``;
          * any other ``status: false`` raises :class:`DGEGError`.

        Args:
            endpoint (str): The endpoint name, e.g. ``"GetDistritos"``.
            params (Mapping[str, object] | None): Query parameters; values are
                sent as strings and ``None`` as an empty string.

        Returns:
            Any: The envelope's ``resultado`` (a list or dict), or ``None`` when
            the API found nothing.

        Raises:
            DGEGError: On HTTP errors, non-JSON answers or API-reported errors.
        """
        query = {k: "" if v is None else str(v) for k, v in (params or {}).items()}
        cache_file = _cache_path(self.cache_dir, endpoint, query)
        payload: Any = None
        if cache_file and cache_file.exists():
            age = time.time() - cache_file.stat().st_mtime
            if age < self.cache_ttl_seconds:
                _log.debug("Cache hit: %s (age %.0fs)", endpoint, age)
                payload = json.loads(cache_file.read_text("utf-8"))
            else:
                _log.debug("Cache expired: %s (age %.0fs)", endpoint, age)
        if payload is None:
            payload = self._fetch_envelope(endpoint, query)
            if cache_file:
                cache_file.write_text(json.dumps(payload), encoding="utf-8")
        if payload.get("status") is True:
            return payload.get("resultado")
        message = str(payload.get("mensagem") or "no message")
        if message.casefold().startswith(_NO_RESULT):
            return None
        msg = f"DGEG API error on {endpoint}: {message}"
        raise DGEGError(msg)

    def _fetch_envelope(
        self, endpoint: str, query: Mapping[str, str]
    ) -> dict[str, Any]:
        """
        Fetch one answer from the network and check it is a JSON envelope.

        Args:
            endpoint (str): The endpoint name.
            query (Mapping[str, str]): Query parameters, already as strings.

        Returns:
            dict[str, Any]: The decoded envelope (``status`` may still be false).

        Raises:
            DGEGError: On an HTTP error, a non-JSON answer or a missing envelope.
        """
        resp = self._get(endpoint, query)
        try:
            payload: Any = resp.json()
        except ValueError:
            payload = None
        if resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP error
            detail = payload.get("Message") if isinstance(payload, dict) else None
            msg = f"DGEG API error on {endpoint} (HTTP {resp.status_code}): {detail or resp.reason or 'no details'}"
            raise DGEGError(msg)
        if not isinstance(payload, dict):
            kind = resp.headers.get("Content-Type", "unknown content")
            msg = (
                f"DGEG returned a non-JSON answer for {endpoint} "
                f"(HTTP {resp.status_code}, {kind}); is the endpoint name right?"
            )
            raise DGEGError(msg)
        if "status" not in payload:
            detail = payload.get("Message") or str(payload)[:200]
            msg = f"DGEG API error on {endpoint}: {detail}"
            raise DGEGError(msg)
        return payload

    # ------------------------------------------------------------------ #
    # Catalogues
    # ------------------------------------------------------------------ #
    def _catalogue(
        self, endpoint: str, params: Mapping[str, object] | None = None
    ) -> list[dict[str, Any]]:
        """
        Read a catalogue endpoint once per process and memoise it.

        Args:
            endpoint (str): A ``Get...`` catalogue endpoint.
            params (Mapping[str, object] | None): Query parameters.

        Returns:
            list[dict[str, Any]]: The catalogue rows (empty when none).
        """
        key = json.dumps([endpoint, sorted((params or {}).items())], default=str)
        if key not in self._memo:
            self._memo[key] = list(self._request(endpoint, params) or [])
        return self._memo[key]

    @staticmethod
    def _id_name_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
        """
        Build a two-column ``id``/``name`` frame from ``Id``/``Descritivo`` rows.

        Args:
            rows (list[dict[str, Any]]): Catalogue rows.

        Returns:
            pd.DataFrame: Columns ``id`` (int) and ``name``, sorted by id.
        """
        frame = pd.DataFrame(
            {
                "id": [int(r["Id"]) for r in rows],
                "name": [r.get("Descritivo") for r in rows],
            },
        )
        return frame.sort_values("id").reset_index(drop=True)

    def fuel_types(self) -> pd.DataFrame:
        """
        List the fuel types the portal reports prices for.

        Ids are what the ``fuels`` filters take (e.g. 3201 is "Gasolina simples
        95" and 2101 is "Gasóleo simples"); names work too.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``unit`` (``litro``, ``kg``
            or ``m3``), ``show_on_website``, ``road_fuel``, ``active`` and
            ``background_color``, sorted by id.
        """
        rows = self._catalogue("GetTiposCombustiveis")
        frame = pd.DataFrame(
            {
                "id": [int(r["Id"]) for r in rows],
                "name": [r.get("Descritivo") for r in rows],
                "unit": [r.get("UnidadeMedida") for r in rows],
                "show_on_website": [bool(r.get("fl_ViewWebSite")) for r in rows],
                "road_fuel": [bool(r.get("fl_rodoviario")) for r in rows],
                "active": [bool(r.get("fl_ativo")) for r in rows],
                "background_color": [r.get("BackGroundColor") for r in rows],
            },
        )
        return frame.sort_values("id").reset_index(drop=True)

    def brands(self) -> pd.DataFrame:
        """
        List the station brands.

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetMarcas"))

    def station_types(self) -> pd.DataFrame:
        """
        List the station types (1 motorway, 2 hypermarket area, 3 other).

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetTiposPostos"))

    def districts(self) -> pd.DataFrame:
        """
        List the 18 districts of mainland Portugal.

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetDistritos"))

    def municipalities(self, district: int | str | None = None) -> pd.DataFrame:
        """
        List municipalities, nationally or within one district.

        Args:
            district (int | str | None): A district id or name, or ``None`` for
                every municipality.

        Returns:
            pd.DataFrame: Columns ``id``, ``name``, ``district_id`` and
            ``district``, sorted by district and name.
        """
        params: dict[str, object] = {}
        if district is not None:
            params["idDistrito"] = self._resolve_one(district, "district")
        rows = self._catalogue("GetMunicipios", params)
        frame = pd.DataFrame(
            {
                "id": [int(r["Id"]) for r in rows],
                "name": [r.get("Descritivo") for r in rows],
                "district_id": [int(r["IdDistrito"]) for r in rows],
                "district": [(r.get("Distrito") or {}).get("Descritivo") for r in rows],
            },
            columns=["id", "name", "district_id", "district"],
        )
        return frame.sort_values(["district_id", "name"]).reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # Name resolution
    # ------------------------------------------------------------------ #
    def _lookup(self, kind: str) -> pd.DataFrame:
        """
        Return the ``id``/``name`` catalogue used to resolve names of a kind.

        Args:
            kind (str): ``"fuel"``, ``"brand"``, ``"station type"``,
                ``"district"`` or ``"municipality"``.

        Returns:
            pd.DataFrame: A frame with at least ``id`` and ``name``.
        """
        readers: dict[str, Callable[[], pd.DataFrame]] = {
            "fuel": self.fuel_types,
            "brand": self.brands,
            "station type": self.station_types,
            "district": self.districts,
            "municipality": self.municipalities,
        }
        return readers[kind]()

    def _resolve(
        self, values: object, kind: str, catalogue: pd.DataFrame | None = None
    ) -> list[int]:
        """
        Resolve ids and/or names to catalogue ids.

        Integers and digit strings pass through as ids without a lookup. Names
        are matched case- and accent-insensitively against the catalogue of
        ``kind``; a name may match several rows (for instance a municipality
        name shared by two districts), in which case all their ids are used.

        Args:
            values (object): An id, a name, a comma-separated string or an
                iterable of those; ``None`` means no filter.
            kind (str): Which catalogue to search (see :meth:`_lookup`).
            catalogue (pd.DataFrame | None): Search this ``id``/``name`` frame
                instead (e.g. one district's municipalities).

        Returns:
            list[int]: The ids, in input order, without duplicates.

        Raises:
            ValueError: If a name matches nothing in the catalogue.
        """
        ids: list[int] = []
        folded: pd.Series[str] | None = None
        for value in _as_list(values):
            if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
                ids.append(int(value))
                continue
            if catalogue is None:
                catalogue = self._lookup(kind)
            if folded is None:
                # Fold every catalogue name once, then compare per value.
                folded = catalogue["name"].map(lambda n: _normalise(str(n)))
            hits = catalogue.loc[folded == _normalise(str(value)), "id"]
            if hits.empty:
                known = ", ".join(sorted(str(n) for n in catalogue["name"])[:20])
                msg = f"Unknown {kind} {value!r}. Known names include: {known}"
                raise ValueError(msg)
            ids.extend(int(i) for i in hits)
        return list(dict.fromkeys(ids))

    def _resolve_one(self, value: object, kind: str) -> int | None:
        """
        Resolve a filter that takes a single id (brand, station type, district).

        Args:
            value (object): An id or a name, or ``None`` for no filter.
            kind (str): Which catalogue to search.

        Returns:
            int | None: The id, or ``None`` when no filter was given.

        Raises:
            ValueError: If the value resolves to several ids or none.
        """
        ids = self._resolve(value, kind)
        if not ids:
            return None
        if len(ids) > 1:
            msg = f"Expected one {kind}, got {value!r} (ids {ids})"
            raise ValueError(msg)
        return ids[0]

    # ------------------------------------------------------------------ #
    # Stations
    # ------------------------------------------------------------------ #
    @overload
    def stations(
        self,
        fuels: object = ...,
        brand: int | str | None = ...,
        station_type: int | str | None = ...,
        district: int | str | None = ...,
        municipalities: object = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def stations(
        self,
        fuels: object = ...,
        brand: int | str | None = ...,
        station_type: int | str | None = ...,
        district: int | str | None = ...,
        municipalities: object = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def stations(
        self,
        fuels: object = None,
        brand: int | str | None = None,
        station_type: int | str | None = None,
        district: int | str | None = None,
        municipalities: object = None,
        *,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Search stations and their current prices, one row per station and fuel.

        Wraps ``PesquisarPostos`` and pages through every match (the API reports
        the total in each row's ``Quantidade``). Prices are parsed from text such
        as ``"1,959 €"`` to floats in euros; ``price_unit`` gives the unit the
        price is quoted per (``litro``, ``kg`` or ``m3``), taken from the price
        text when it carries one and from the fuel catalogue otherwise.

        Args:
            fuels (object): Fuel ids or names (``3201``, ``"Gasóleo simples"``,
                ``[3201, 2101]`` or ``"3201,2101"``); ``None`` for all fuels.
            brand (int | str | None): One brand id or name, e.g. ``"GALP"``.
            station_type (int | str | None): One station-type id or name.
            district (int | str | None): One district id or name.
            municipalities (object): Municipality ids or names; ``None`` for
                all. Names are looked up within ``district`` when it is given.
            tidy (bool): Return the shape shared with the author's other API
                wrappers instead (see :func:`_tidy_prices`): ``date`` (the
                price's ``updated_at``), ``station_id``, ``fuel``, ``value``
                (EUR) and ``unit`` (e.g. ``EUR/litro``).
            as_polars (bool): Return a ``polars.DataFrame`` (needs the
                ``polars`` extra); works with ``tidy`` too.

        Returns:
            pd.DataFrame | pl.DataFrame: Columns ``station_id``, ``name``,
            ``brand``, ``station_type``, ``fuel``, ``price``, ``price_unit``,
            ``updated_at`` (datetime, local time), ``district``,
            ``municipality``, ``address``, ``locality``, ``postal_code``,
            ``latitude`` and ``longitude`` (or the tidy shape). Empty (with
            these columns) when nothing matches.
        """
        district_id = self._resolve_one(district, "district")
        if municipalities is not None and district_id is not None:
            muni_ids = self._resolve(
                municipalities, "municipality", self.municipalities(district_id)
            )
        else:
            muni_ids = self._resolve(municipalities, "municipality")
        params: dict[str, object] = {
            "idsTiposComb": ",".join(map(str, self._resolve(fuels, "fuel"))),
            "idMarca": self._resolve_one(brand, "brand"),
            "idTipoPosto": self._resolve_one(station_type, "station type"),
            "idDistrito": district_id,
            "idsMunicipios": ",".join(map(str, muni_ids)),
            "qtdPorPagina": _STATION_PAGE,
        }
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = self._request("PesquisarPostos", {**params, "pagina": page}) or []
            rows.extend(batch)
            total = int(batch[0].get("Quantidade") or 0) if batch else 0
            _log.debug(
                "PesquisarPostos: page %d, %d rows (%d of %d so far)",
                page,
                len(batch),
                len(rows),
                total,
            )
            if len(batch) < _STATION_PAGE or len(rows) >= total:
                break
            page += 1
        frame = self._tidy_stations(rows)
        _log.info("Fetched %d station prices in %d page(s)", len(frame), page)
        return _finish(_tidy_prices(frame) if tidy else frame, as_polars=as_polars)

    def _tidy_stations(self, rows: list[dict[str, Any]]) -> pd.DataFrame:
        """
        Turn raw ``PesquisarPostos`` rows into the tidy station frame.

        Args:
            rows (list[dict[str, Any]]): Raw rows from every page.

        Returns:
            pd.DataFrame: The tidy frame described in :meth:`stations`.
        """
        columns = [*_STATION_COLUMNS.values()]
        columns.insert(columns.index("price") + 1, "price_unit")
        if not rows:
            return pd.DataFrame(columns=columns)
        raw = pd.DataFrame(rows).rename(columns=_STATION_COLUMNS)
        frame = raw.reindex(columns=[c for c in columns if c != "price_unit"])
        parsed = [_parse_price(v) for v in frame["price"]]
        frame["price"] = pd.to_numeric(
            pd.Series([p for p, _ in parsed], index=frame.index), errors="coerce"
        )
        units = pd.Series([u for _, u in parsed], index=frame.index, dtype="object")
        if units.isna().any():
            catalogue = self.fuel_types()
            by_name = dict(zip(catalogue["name"], catalogue["unit"], strict=True))
            units = units.fillna(frame["fuel"].map(by_name))
        frame.insert(list(frame.columns).index("price") + 1, "price_unit", units)
        frame["updated_at"] = pd.to_datetime(frame["updated_at"], errors="coerce")
        frame["station_id"] = frame["station_id"].astype("int64")
        frame = frame.drop_duplicates(subset=["station_id", "fuel"])
        return frame.sort_values(["fuel", "price", "station_id"]).reset_index(drop=True)

    def station(self, station_id: int) -> Station:
        """
        Read one station's details and price board (``GetDadosPosto``).

        Args:
            station_id (int): The station id, as in :meth:`stations`.

        Returns:
            Station: The station's details; ``prices`` holds the parsed price
            board.

        Raises:
            ValueError: If no station has this id (the API then answers with all
                fields null).
        """
        data = self._request("GetDadosPosto", {"id": int(station_id)}) or {}
        if not data.get("Nome"):
            msg = f"No station with id {station_id}"
            raise ValueError(msg)
        address = data.get("Morada") or {}
        hours = data.get("HorarioPosto") or {}
        prices = []
        for item in data.get("Combustiveis") or []:
            price, unit = _parse_price(item.get("Preco"))
            prices.append(
                {
                    "fuel": item.get("TipoCombustivel"),
                    "price": price,
                    "price_unit": unit,
                    "updated_at": pd.to_datetime(
                        item.get("DataAtualizacao"), errors="coerce"
                    ),
                },
            )
        notes = data.get("Observacoes")
        return Station(
            id=int(station_id),
            name=str(data["Nome"]),
            brand=data.get("Marca"),
            usage=data.get("Utilizacao"),
            station_type=data.get("TipoPosto"),
            district=address.get("Distrito"),
            municipality=address.get("Municipio"),
            address=address.get("Morada"),
            locality=address.get("Localidade"),
            postal_code=address.get("CodPostal"),
            latitude=address.get("Latitude"),
            longitude=address.get("Longitude"),
            direction=address.get("Sentido"),
            opening_hours={
                "weekdays": hours.get("DiasUteis"),
                "saturday": hours.get("Sabado"),
                "sunday": hours.get("Domingo"),
                "holiday": hours.get("Feriado"),
            },
            services=[s.get("Descritivo") for s in data.get("Servicos") or []],
            payment_methods=[
                m.get("Descritivo") for m in data.get("MeiosPagamento") or []
            ],
            prices=prices,
            other_services=data.get("OutrosServicos"),
            notes=None if notes in {None, "", "-"} else notes,
        )

    @overload
    def station_prices(
        self,
        station_id: int,
        *,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def station_prices(
        self,
        station_id: int,
        *,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def station_prices(
        self,
        station_id: int,
        *,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Return one station's current price board as a DataFrame.

        Args:
            station_id (int): The station id, as in :meth:`stations`.
            tidy (bool): Return the shared tidy shape (as in :meth:`stations`).
            as_polars (bool): Return a ``polars.DataFrame`` (``polars`` extra).

        Returns:
            pd.DataFrame | pl.DataFrame: Columns ``station_id``, ``fuel``,
            ``price`` (EUR), ``price_unit`` and ``updated_at`` (or the tidy
            shape).
        """
        frame = _prices_frame(self.station(station_id))
        return _finish(_tidy_prices(frame) if tidy else frame, as_polars=as_polars)

    # ------------------------------------------------------------------ #
    # Daily national averages
    # ------------------------------------------------------------------ #
    @overload
    def daily_averages(
        self,
        fuels: object = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def daily_averages(
        self,
        fuels: object = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def daily_averages(
        self,
        fuels: object = None,
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Download the daily national average prices (``PMD``).

        DGEG publishes, for each day and fuel, the mean price across reporting
        stations, the mean before discounts, the standard deviation, the
        minimum and maximum and the number of stations. The history starts on
        2008-11-18 for the "especial" fuels (with ``num_stations`` 0 until
        2009-12-21); "Gasóleo simples" and "Gasolina simples 95" start in
        spring 2015, with full coverage from 2015-06-01. The latest day is
        usually yesterday.

        The endpoint pages by date: a page of N holds N dates for every fuel
        asked for. Pages are fetched until one holds fewer than N dates or the
        API reports nothing found.

        Args:
            fuels (object): Fuel ids or names; ``None`` for every fuel.
            start (str | dt.date | None): First day, ``YYYY-MM-DD``. Defaults to
                30 days before ``end``.
            end (str | dt.date | None): Last day, ``YYYY-MM-DD``. Defaults to
                today.
            tidy (bool): Return the shape shared with the author's other API
                wrappers instead (see :func:`_tidy_daily`): ``date``,
                ``fuel``, ``variable`` (the measure, e.g. ``mean_price`` or
                ``num_stations``), ``value`` and ``unit`` (``EUR/litro`` for
                prices, ``<NA>`` for ``num_stations``).
            as_polars (bool): Return a ``polars.DataFrame`` (needs the
                ``polars`` extra); works with ``tidy`` too.

        Returns:
            pd.DataFrame | pl.DataFrame: Columns ``date``, ``fuel``, ``unit``,
            ``num_stations`` (int), ``mean_price``,
            ``mean_price_before_discount``, ``price_std``, ``min_price``,
            ``max_price`` and ``mean_price_4dp`` (floats, EUR per unit),
            sorted by date and fuel (or the tidy shape). Empty when nothing is
            published.

        Raises:
            ValueError: If ``start`` is after ``end`` or a date is malformed.
        """
        last = _to_date(end, dt.datetime.now(tz=dt.timezone.utc).date())
        first = _to_date(start, last - dt.timedelta(days=30))
        if first > last:
            msg = f"start ({first}) is after end ({last})"
            raise ValueError(msg)
        params: dict[str, object] = {
            "idsTiposComb": ",".join(map(str, self._resolve(fuels, "fuel"))),
            "dataIni": first.isoformat(),
            "dataFim": last.isoformat(),
            "qtdPorPagina": _PMD_PAGE,
            "orderDesc": 0,
        }
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = self._request("PMD", {**params, "pagina": page}) or []
            rows.extend(batch)
            _log.debug("PMD: page %d, %d rows (%d so far)", page, len(batch), len(rows))
            if len({r.get("Data") for r in batch}) < _PMD_PAGE:
                break
            page += 1
        frame = self._tidy_averages(rows)
        _log.info(
            "Fetched %d daily averages (%s to %s) in %d page(s)",
            len(frame),
            first,
            last,
            page,
        )
        return _finish(_tidy_daily(frame) if tidy else frame, as_polars=as_polars)

    @staticmethod
    def _tidy_averages(rows: list[dict[str, Any]]) -> pd.DataFrame:
        """
        Turn raw ``PMD`` rows into the tidy daily-average frame.

        Args:
            rows (list[dict[str, Any]]): Raw rows from every page.

        Returns:
            pd.DataFrame: The tidy frame described in :meth:`daily_averages`.
        """
        columns = list(_PMD_COLUMNS.values())
        if not rows:
            return pd.DataFrame(columns=columns)
        frame = pd.DataFrame(rows).rename(columns=_PMD_COLUMNS).reindex(columns=columns)
        frame["date"] = pd.to_datetime(frame["date"], format="%Y-%m-%d")
        num = pd.to_numeric(frame["num_stations"], errors="coerce")
        frame["num_stations"] = num.astype("int64" if num.notna().all() else "Int64")
        for col in _PMD_PRICES:
            frame[col] = _price_column(frame[col])
        frame = frame.drop_duplicates(subset=["date", "fuel"])
        return frame.sort_values(["date", "fuel"]).reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # Writers
    # ------------------------------------------------------------------ #
    def _frame(self, dataset: str, kwargs: Mapping[str, Any]) -> pd.DataFrame:
        """
        Fetch a named dataset by calling the method of the same name.

        Args:
            dataset (str): One of ``stations``, ``daily_averages``,
                ``station_prices``, ``fuel_types``, ``brands``,
                ``station_types``, ``districts`` or ``municipalities``.
            kwargs (Mapping[str, Any]): Arguments for that method.

        Returns:
            pd.DataFrame: The fetched frame.

        Raises:
            ValueError: If ``dataset`` is not one of the names above.
        """
        if kwargs.get("as_polars"):
            msg = "as_polars is not supported by the writers; they write pandas frames"
            raise ValueError(msg)
        readers: dict[str, Callable[..., pd.DataFrame]] = {
            "stations": self.stations,
            "daily_averages": self.daily_averages,
            "station_prices": self.station_prices,
            "fuel_types": self.fuel_types,
            "brands": self.brands,
            "station_types": self.station_types,
            "districts": self.districts,
            "municipalities": self.municipalities,
        }
        key = dataset.replace("-", "_")
        if key not in readers:
            msg = f"Unknown dataset {dataset!r}; choose one of {', '.join(readers)}"
            raise ValueError(msg)
        return readers[key](**kwargs)

    def to_csv(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        Fetch a dataset and write it to a CSV file in one step.

        Args:
            path (str | Path): Destination path.
            dataset (str): Which method to call (see :meth:`_frame`), e.g.
                ``"stations"`` or ``"daily_averages"``.
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        frame.to_csv(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_excel(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        Fetch a dataset and write it to an Excel (.xlsx) workbook in one step.

        Args:
            path (str | Path): Destination ``.xlsx`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        frame.to_excel(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_parquet(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        Fetch a dataset and write it to a Parquet file in one step.

        Args:
            path (str | Path): Destination ``.parquet`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        frame.to_parquet(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_json(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        Fetch a dataset and write it as JSON records (ISO dates) in one step.

        Args:
            path (str | Path): Destination ``.json`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        frame.to_json(path, orient="records", date_format="iso", force_ascii=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    def _fresh(self, dataset: str, kwargs: Mapping[str, Any]) -> pd.DataFrame:
        """
        Fetch a dataset that :meth:`update_csv` can key, or refuse.

        Args:
            dataset (str): ``daily_averages``, ``stations`` or
                ``station_prices`` (dashes allowed).
            kwargs (Mapping[str, Any]): Arguments for that method.

        Returns:
            pd.DataFrame: The fetched frame.

        Raises:
            ValueError: For a catalogue (ids and names have no time key).
        """
        if dataset.replace("-", "_") not in _UPDATABLE:
            msg = (
                f"update_csv/new_observations need a dataset with a time key; "
                f"choose one of {', '.join(_UPDATABLE)}, not {dataset!r}"
            )
            raise ValueError(msg)
        return self._frame(dataset, kwargs)

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        dataset: str = "daily_averages",
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Fetch only the rows missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`. Given what you
        already hold (a DataFrame or a CSV path), it fetches the dataset and
        returns only rows whose key is not stored yet, plus (with
        ``include_revisions``) rows whose values changed. See
        :meth:`update_csv` for the keys.

        Args:
            existing (pd.DataFrame | str | Path): The prior extract or a CSV
                path (a missing file counts as empty).
            dataset (str): ``daily_averages`` (default), ``stations`` or
                ``station_prices``.
            include_revisions (bool): Also return revised values.
            **kwargs (Any): Arguments for the dataset's method (``fuels``,
                ``start``, ``end``, ``tidy``, ...). Use the shape (``tidy`` or
                not) of ``existing``.

        Returns:
            pd.DataFrame: The missing (and optionally revised) rows.
        """
        fresh = self._fresh(dataset, kwargs)
        key = _key_columns(fresh)
        new = _select_new(
            fresh,
            _read_existing(existing, fresh, key),
            key,
            include_revisions=include_revisions,
        )
        _log.info(
            "%s: %d new/revised rows versus the existing extract", dataset, len(new)
        )
        return new

    def update_csv(self, path: str | Path, dataset: str, **kwargs: Any) -> pd.DataFrame:
        """
        Incrementally update a CSV with new and revised rows.

        The first run (file missing) writes the full extract. Later runs read
        the file, fetch the dataset, upsert on the row key, overwrite revised
        values, append new rows and keep the stored history the new pull no
        longer covers. If nothing changed the file is left untouched.

        Keys: ``date`` and ``fuel`` for ``daily_averages`` (a daily time
        series); ``station_id``, ``fuel`` and ``updated_at`` for ``stations``
        and ``station_prices``. Station prices are a live snapshot, so for them
        the file grows into a log of price changes: a station's new price
        (with a new ``updated_at``) is appended next to the old one. In the
        tidy shape the keys are the dimension columns plus ``date``
        (``variable`` too for daily averages).

        Args:
            path (str | Path): The CSV to create or update in place.
            dataset (str): ``daily_averages``, ``stations`` or
                ``station_prices``.
            **kwargs (Any): Arguments for the dataset's method (``fuels``,
                ``start``, ``end``, ``tidy``, ...). Use the same shape on
                every run.

        Returns:
            pd.DataFrame: The rows added or revised; empty when already up to
            date.
        """
        path = Path(path)
        fresh = self._fresh(dataset, kwargs)
        if not path.exists():
            fresh.to_csv(path, index=False)
            _log.info("Created %s with %d rows", path, len(fresh))
            return fresh
        key = _key_columns(fresh)
        existing = _read_existing(path, fresh, key)
        changed = _select_new(fresh, existing, key)
        if changed.empty:
            _log.info("%s is already up to date", path)
            return changed
        # Upsert: the fresh row wins on a key collision (keep="last"), so
        # revisions overwrite; stored rows the fresh pull lacks are kept.
        combined = (
            pd.concat([existing, _key_as_text(fresh, key)], ignore_index=True)
            .drop_duplicates(subset=key, keep="last")
            .sort_values(_sort_order(key), kind="stable")
            .reset_index(drop=True)
        )
        combined.to_csv(path, index=False)
        _log.info(
            "Upserted %d new/revised rows into %s (%d rows total)",
            len(changed),
            path,
            len(combined),
        )
        return changed


# --------------------------------------------------------------------------- #
# Tidy output, polars and incremental helpers
# --------------------------------------------------------------------------- #

# Datasets with a time key, which update_csv / new_observations can upsert.
_UPDATABLE = ("daily_averages", "stations", "station_prices")

# Measures of the daily averages, in output order, for the tidy ``variable``.
_PMD_MEASURES = ["num_stations", *_PMD_PRICES]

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


def _tidy_unit(unit: pd.Series[Any]) -> pd.Series[Any]:
    """
    Turn a per-unit label (``litro``, ``kg``) into a price unit (``EUR/litro``).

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
    Convert a station-price frame to the tidy shape shared by the wrappers.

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
    tidy = pd.DataFrame(
        {
            "date": pd.to_datetime(frame["updated_at"]).astype("datetime64[ns]"),
            "station_id": frame["station_id"].astype(str).astype(pd.StringDtype()),
            "fuel": frame["fuel"].astype(pd.StringDtype()),
            "value": pd.to_numeric(frame["price"], errors="coerce").astype("float64"),
            "unit": _tidy_unit(frame["price_unit"]),
        },
        columns=["date", "station_id", "fuel", "value", "unit"],
    )
    return tidy.sort_values(["station_id", "fuel", "date"], kind="stable").reset_index(
        drop=True
    )


def _tidy_daily(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Convert the daily-average frame to the tidy shape shared by the wrappers.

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
    unit = _tidy_unit(long["unit"]).mask(long["variable"] == "num_stations")
    tidy = pd.DataFrame(
        {
            "date": pd.to_datetime(long["date"]).astype("datetime64[ns]"),
            "fuel": long["fuel"].astype(pd.StringDtype()),
            "variable": long["variable"].astype(pd.StringDtype()),
            "value": pd.to_numeric(long["value"], errors="coerce").astype("float64"),
            "unit": unit,
        },
        columns=["date", "fuel", "variable", "value", "unit"],
    )
    return tidy.sort_values(["fuel", "variable", "date"], kind="stable").reset_index(
        drop=True
    )


@overload
def _finish(frame: pd.DataFrame, *, as_polars: Literal[False]) -> pd.DataFrame: ...


@overload
def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame: ...


def _finish(frame: pd.DataFrame, *, as_polars: bool) -> pd.DataFrame | pl.DataFrame:
    """
    Return ``frame``, converted to polars when asked.

    Args:
        frame (pd.DataFrame): The result.
        as_polars (bool): Convert to a ``polars.DataFrame``.

    Returns:
        pd.DataFrame | pl.DataFrame: The frame, as pandas or polars.
    """
    return _as_polars(frame) if as_polars else frame


def _as_polars(frame: pd.DataFrame) -> pl.DataFrame:
    """
    Convert a pandas frame to polars, importing polars only when asked.

    Args:
        frame (pd.DataFrame): The frame to convert.

    Returns:
        pl.DataFrame: The same data as a ``polars.DataFrame``.

    Raises:
        ImportError: If polars is not installed.
    """
    try:
        import polars as pl  # Optional extra, imported on demand.
    except ImportError as exc:
        msg = 'polars is not installed; install it with pip install "dgeg-fuel-api[polars]"'
        raise ImportError(msg) from exc
    return pl.from_pandas(frame)


def _key_columns(frame: pd.DataFrame) -> list[str]:
    """
    Return the columns that identify a row of an updatable dataset.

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
    Order key columns for sorting: dimensions first, time last.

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
    Copy ``frame`` with its key in a comparable form.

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


def _read_existing(
    existing: pd.DataFrame | str | Path, fresh: pd.DataFrame, key: list[str]
) -> pd.DataFrame:
    """
    Load a prior extract (frame or CSV path) in a form comparable to ``fresh``.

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
    """
    if isinstance(existing, (str, Path)):
        path = Path(existing)
        if not path.exists():
            return fresh.iloc[0:0].copy()
        frame = pd.read_csv(path, dtype=dict.fromkeys(key, str))
    else:
        frame = existing.copy()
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
    Compare two aligned columns; two missing values count as equal.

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
    Return the rows of ``fresh`` that are new (or revised) versus ``existing``.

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


class _PlainFormatter(logging.Formatter):
    """
    A file formatter that always renders tracebacks without color.

    ``logging`` caches a record's formatted traceback in ``exc_text`` for the
    next handler. The colored console formatter (on Python 3.13+) renders it
    with ANSI color codes, which would then leak into the log file; this
    formatter ignores the cache and formats the traceback itself.
    """

    def format(self, record: logging.LogRecord) -> str:
        """
        Format a record, re-rendering any traceback as plain text.

        Args:
            record (logging.LogRecord): The record to format.

        Returns:
            str: The formatted line(s).
        """
        cached, record.exc_text = record.exc_text, None
        try:
            return super().format(record)
        finally:
            record.exc_text = cached


def _configure_logging(level: str = "WARNING", log_file: str | None = None) -> None:
    """
    Attach the CLI's console (and optional file) handlers to the package logger.

    Only the command line calls this; the library itself never configures
    logging. The console handler writes colored records to stderr, so stdout
    keeps only the command's output and can still be piped. The file handler,
    when requested, appends every record down to DEBUG with full timestamps,
    whatever the console level. Calling it again replaces the handlers it added
    earlier rather than stacking duplicates.

    Args:
        level (str): Console threshold, one of ``DEBUG``, ``INFO``, ``WARNING``
            or ``ERROR`` (case-insensitive).
        log_file (str | None): Path of a log file to append to, or ``None`` for
            console logging only.

    Raises:
        ValueError: If ``level`` is not one of the accepted names.
    """
    # Imported lazily, like fire: only the CLI needs colored output.
    import colorlog

    name = level.upper()
    if name not in _LOG_LEVELS:
        msg = f"log_level must be one of {', '.join(_LOG_LEVELS)}, got {level!r}."
        raise ValueError(msg)
    console_level = getattr(logging, name)

    # Drop the handlers a previous call installed, keep anything else.
    for handler in list(_log.handlers):
        if getattr(handler, _CLI_HANDLER_FLAG, False):
            _log.removeHandler(handler)
            handler.close()

    console = colorlog.StreamHandler(sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(
        colorlog.ColoredFormatter(
            "%(log_color)s%(asctime)s - %(levelname)s%(reset)s %(message)s",
            datefmt="%H:%M:%S",
            log_colors={
                "DEBUG": "cyan",
                "INFO": "green",
                "WARNING": "yellow",
                "ERROR": "red",
                "CRITICAL": "red,bg_white",
            },
        )
    )
    handlers: list[logging.Handler] = [console]

    if log_file:
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            _PlainFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        )
        handlers.append(file_handler)

    for handler in handlers:
        setattr(handler, _CLI_HANDLER_FLAG, True)
        _log.addHandler(handler)
    # The logger must pass the most verbose level any handler wants.
    _log.setLevel(logging.DEBUG if log_file else console_level)


class _Cli:
    """
    Command-line facade over :class:`DGEGFuel`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with ``--out``
    they are written to a file instead, the suffix picking the format
    (``.xlsx``, ``.parquet``, ``.json``, anything else CSV). A bare output
    filename is written into ``outputs/``.

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level`` and ``--log-file``.
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        Set up CLI logging and a default :class:`DGEGFuel` client.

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

    @staticmethod
    def _resolve_out(path: str) -> str:
        """
        Route a bare filename into the ``outputs/`` folder.

        A path with no directory part (e.g. ``data.csv``) is written under
        ``outputs/`` (created if needed); a path that already has a directory,
        relative or absolute, is returned unchanged.

        Args:
            path (str): The user-supplied destination path.

        Returns:
            str: The resolved path to write to.
        """
        candidate = Path(path)
        if candidate.parent == Path():
            outputs = Path("outputs")
            outputs.mkdir(exist_ok=True)
            return str(outputs / candidate.name)
        return path

    def _emit(self, dataset: str, out: str | None, **kwargs: Any) -> str:
        """
        Print a dataset as text, or write it to ``out``.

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
        List the fuel types and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("fuel_types", out)

    def brands(self, out: str | None = None) -> str:
        """
        List the station brands and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("brands", out)

    def station_types(self, out: str | None = None) -> str:
        """
        List the station types and their ids.

        Args:
            out (str | None): Write to this file instead of printing.

        Returns:
            str: The table, or a status line.
        """
        return self._emit("station_types", out)

    def districts(self, out: str | None = None) -> str:
        """
        List the districts and their ids.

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
        List municipalities, optionally within one district.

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
        Search stations and their current prices.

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
        Show one station's details and prices, or write its prices to ``out``.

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
        Download daily national average prices.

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
            start=None if start is None else str(start),
            end=None if end is None else str(end),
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
    ) -> str:
        """
        Incrementally update a CSV (``dgeg-fuel update-csv PATH ...``).

        Args:
            path (str): The CSV to create or update; a bare name goes to
                ``outputs/``.
            dataset (str): ``daily_averages`` (default) or ``stations`` (a log
                of price changes).
            fuels (Any): Fuel ids or names, comma-separated; all if omitted.
            start (str | None): First day for ``daily_averages``.
            end (str | None): Last day for ``daily_averages``.
            tidy (bool): Keep the file in the shared tidy shape.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        kwargs: dict[str, Any] = {"fuels": fuels, "tidy": bool(tidy)}
        if dataset.replace("-", "_") == "daily_averages":
            kwargs["start"] = None if start is None else str(start)
            kwargs["end"] = None if end is None else str(end)
        path = self._resolve_out(path)
        changed = self._dgeg.update_csv(path, dataset, **kwargs)
        return f"Wrote {len(changed):,} new/revised rows -> {path}"


def main() -> None:
    """
    Run the Fire-generated command-line interface.

    Raises:
        SystemExit: With code 1 after printing a one-line message for an
            expected error (unknown name, API error, network failure).
    """
    import fire

    try:
        fire.Fire(_Cli, name="dgeg-fuel")
    except (ValueError, DGEGError, requests.RequestException) as exc:
        # Turn expected errors into a one-line message. The traceback still goes
        # to the log (shown with --log-level DEBUG, always written to --log-file).
        _log.debug("Command failed", exc_info=True)
        print(f"Error: {exc}", file=sys.stderr)  # ruff: ignore[print] - CLI error output
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
