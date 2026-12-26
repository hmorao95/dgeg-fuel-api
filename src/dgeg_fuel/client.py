"""
This module holds the client and helpers for the Portuguese DGEG fuel-price portal.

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
    friends) and throttles requests (every call goes to the API; nothing is
    stored on disk unless you export it),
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

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For default date ranges and date parsing
import importlib.metadata  # For the package version in the User-Agent
import json  # For the in-memory catalogue memo key
import numbers  # For accepting NumPy integers as ids
from pathlib import Path  # For the output file paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For loose JSON and keyword types
    Literal,  # For the ``as_polars`` overloads
    overload,  # For the pandas or polars return types
    override,  # For the hooks that override the base client
)

import pandas as pd  # For the DataFrames the client returns

# Shared plumbing of the author's API wrappers: the client base class (session,
# throttle, retries), rate limits and logging.
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.http import (
    RateLimit,  # For the request rate limit
    RetryPolicy,  # For the retry rules
)
from wrapkit.log import package_logger  # For the package logger

from dgeg_fuel.exceptions import DGEGError  # For the package error
from dgeg_fuel.frames import (
    _finish,  # For pandas or polars output
    _tidy_daily,  # For the tidy daily averages
    _tidy_prices,  # For the tidy station prices
    _write_excel,  # For writing Excel workbooks
    _write_whole,  # For keeping an earlier file when a write fails
)
from dgeg_fuel.incremental import (
    _UPDATABLE,  # For the updatable datasets
    _gap_text,  # For naming the fuels that lack days
    _gaps,  # For finding the fuels that lack days
    _key_columns,  # For the columns that identify a row
    _read_existing,  # For loading a prior extract
    _select_new,  # For picking new or revised rows
    _stored_spans,  # For the days a stored extract holds
    _update_csv,  # For the update of a stored CSV
    _update_start,  # For the first day an update asks for
)
from dgeg_fuel.models import Station  # For the station record
from dgeg_fuel.parsing import (
    _PMD_COLUMNS,  # For the PMD column names
    _PMD_PRICES,  # For the PMD price columns
    _STATION_COLUMNS,  # For the station column names
    _as_list,  # For turning filter values into lists
    _is_error,  # For spotting an error envelope
    _mask_placeholders,  # For the zeros sent for unpublished averages
    _normalise,  # For folding names before matching
    _parse_price,  # For parsing price text
    _price_column,  # For parsing price columns
    _prices_frame,  # For a station's price board
    _to_date,  # For parsing date bounds
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,  # For the dataset reader tables
        Mapping,  # For the request parameters
    )

    # polars is an optional extra; only its type is needed at check time.
    import polars as pl  # For the polars return types
    import requests  # For the type of the session argument
    from wrapkit.http import Throttle  # For the type of the client's throttle

# Every endpoint lives under this prefix.
_BASE_URL = "https://precoscombustiveis.dgeg.gov.pt/api/PrecoComb/"

try:
    _VERSION = importlib.metadata.version("dgeg-fuel-api")
except (
    importlib.metadata.PackageNotFoundError
):  # pragma: no cover - source tree without install
    _VERSION = "unknown"

# An honest User-Agent naming the client; the API accepts it (checked live on
# 2026-12-05).
_USER_AGENT = f"dgeg-fuel-api/{_VERSION} (+https://github.com/hmorao95/dgeg-fuel-api)"

# Rows per station-search page. The API accepts at least 5000; 1000 keeps each
# response small while a national search still needs only ~15 pages.
_STATION_PAGE = 1000

# Dates per page of daily averages. The PMD endpoint pages by *date*, not by row:
# a page of N holds N dates times the number of fuels requested.
_PMD_PAGE = 500

# DGEG publishes no rate limit (nor a robots.txt Crawl-delay), so the client
# keeps to one request per second. A caller may go slower, never faster.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source="no published limit; client default (read 2026-12-05)",
)

# Every client in the process shares one request budget under this key.
_THROTTLE_KEY = "precoscombustiveis.dgeg.gov.pt"

# Retried answers: 429 (rate limited) and every 5xx.
_RETRY_STATUSES = frozenset({429, *range(500, 600)})

# Earliest date in the daily-average history (found by probing the API).
EARLIEST_DAILY_AVERAGE = dt.date(2008, 11, 18)

# The package logger. As a library it only emits records; its NullHandler keeps
# them silent until an application (or the CLI, see ``_configure_logging``)
# attaches a handler, e.g. ``logging.getLogger("dgeg_fuel").setLevel("DEBUG")``.
_log = package_logger("dgeg_fuel")


def _loggable(params: Mapping[str, str]) -> str:
    """
    This function renders request parameters for a log line, leaving out empty filters.

    The client sends every filter, blank when unused (``idMarca=``); dropping
    those keeps the line short. The API takes no key, so nothing is secret.

    Args:
        params (Mapping[str, str]): Query parameters, already as strings.

    Returns:
        str: ``name=value`` pairs joined by ``&``.
    """
    return "&".join(f"{k}={v}" for k, v in params.items() if v)


class DGEGFuel(BaseClient):
    """
    This class is the client for the DGEG fuel-price API (``precoscombustiveis.dgeg.gov.pt``).

    The API needs no key. All requests go through :meth:`_request`, which
    throttles, retries rate-limit and server errors, and unwraps the API's
    ``{"status", "mensagem", "resultado"}`` envelope. The session, the
    User-Agent, the timeout, the throttle and the retries come from
    :class:`wrapkit.client.BaseClient`.

    Requests are spaced by :data:`RATE_LIMIT` (one per second; DGEG publishes
    no limit). Every client in the process shares that budget, and every
    attempt, retries included, waits its turn.

    Args:
        timeout (float): Per-request timeout in seconds.
        requests_per_second (float | None): Client-side rate (every call
            waits its turn). ``None`` means :data:`RATE_LIMIT`'s rate, one per second; it
            no longer turns the throttle off. A slower rate is allowed.
        max_retries (int): How often a 429, a 5xx or a dropped connection is
            retried.
        backoff (float): First retry wait in seconds; doubles on each retry.
            A numeric ``Retry-After`` on a 429 or 503 is waited out instead, up
            to 120 s; a longer one is not retried.
        session (requests.Session | None): Optional pre-configured session. A
            session the client creates gets a User-Agent naming this package.
    """

    distribution = "dgeg-fuel-api"
    project_url = "https://github.com/hmorao95/dgeg-fuel-api"
    default_base_url = _BASE_URL
    default_timeout = 30.0
    rate_limit = RATE_LIMIT
    throttle_key = _THROTTLE_KEY
    logger = _log
    error_class = DGEGError
    # Answers are decoded with the encoding requests picks, not a forced one.
    response_encoding = None
    # A caller's session keeps a User-Agent of its own (requests' default one
    # is replaced by the client's); the session the client creates carries
    # it in its headers.
    force_user_agent = False
    session_user_agent = True
    # max_retries and backoff can be changed on the client: _retry_policy
    # builds the rules again for every request.
    live_retry_policy = True

    def __init__(
        self,
        timeout: float = 30.0,
        requests_per_second: float | None = None,
        max_retries: int = 3,
        backoff: float = 1.0,
        session: requests.Session | None = None,
    ) -> None:
        """
        This method initialises the client; it performs no network access.

        Args:
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Network-request rate; ``None``
                for :data:`RATE_LIMIT`'s rate. A faster one makes the throttle
                raise ``RateLimitError``.
            max_retries (int): Retries after a 429, a 5xx or a dropped
                connection.
            backoff (float): Initial retry wait in seconds.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        # Read by _retry_policy on every request (live_retry_policy), so a
        # change takes effect.
        self.max_retries = max_retries
        self.backoff = backoff
        super().__init__(
            timeout=timeout, session=session, requests_per_second=requests_per_second
        )
        if session is None:
            self.session.headers["Accept"] = "application/json"
        # One budget per host: shared by every client in this process. Public
        # and replaceable; every request waits on whatever it holds.
        self.throttle: Throttle = self._throttle
        # In-process, in-memory memo of catalogue answers, used for name
        # resolution (one request per catalogue per client); never on disk.
        self._memo: dict[str, list[dict[str, Any]]] = {}

    # ------------------------------------------------------------------ #
    # BaseClient hooks
    # ------------------------------------------------------------------ #
    @override
    def _user_agent(self) -> str:
        """
        This method returns the User-Agent: the package, its version and its home page.

        Returns:
            str: For example ``dgeg-fuel-api/0.1.0
            (+https://github.com/hmorao95/dgeg-fuel-api)``.
        """
        return _USER_AGENT

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method returns what ``repr`` shows: the timeout and the retry settings.

        Returns:
            dict[str, object]: ``timeout``, ``max_retries`` and ``backoff``.
        """
        return {
            **super()._repr_fields(),
            "max_retries": self.max_retries,
            "backoff": self.backoff,
        }

    @override
    def _retry_policy(self) -> RetryPolicy:
        """
        This method returns the retry rules from ``max_retries`` and ``backoff``.

        Asked again for every request (``live_retry_policy``), so a change
        to either attribute applies to the next request.

        Returns:
            RetryPolicy: 429 and every 5xx retried ``max_retries`` times,
            waits doubling from ``backoff`` without jitter; a numeric
            ``Retry-After`` on a 429 or 503 is waited out up to 120 s.
        """
        return RetryPolicy(
            max_retries=self.max_retries,
            statuses=_RETRY_STATUSES,
            backoff=self.backoff,
            jitter=False,
        )

    @override
    def _throttle_for(self, path_or_url: str) -> Throttle:
        """
        This method returns the throttle every request waits on: :attr:`throttle`.

        Args:
            path_or_url (str): The endpoint (one throttle serves them all).

        Returns:
            Throttle: The client's ``throttle`` attribute.
        """
        del path_or_url
        return self.throttle

    @override
    def _announce(
        self,
        method: str,
        label: str,
        pairs: list[tuple[str, Any]],
        body: object = None,
    ) -> None:
        """
        This method logs a request at DEBUG, without its empty filters.

        Args:
            method (str): The HTTP method.
            label (str): The endpoint.
            pairs (list[tuple[str, Any]]): The query parameters.
            body (object): The request body (none: every request is a GET).
        """
        del body
        self.logger.debug("%s %s %s", method, label, _loggable(dict(pairs)))

    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method raises :class:`DGEGError` for an error status.

        The message carries the API's ``Message`` (or the reason phrase), and
        the ``Retry-After`` of an answer whose wait was too long to retry.

        Args:
            resp (requests.Response): The answer.
            label (str): The endpoint.

        Raises:
            DGEGError: For a status of 400 or more.
        """
        if resp.status_code < 400:  # ruff: ignore[magic-value-comparison] - HTTP error
            return
        try:
            payload: Any = resp.json()
        except ValueError:
            payload = None
        detail = payload.get("Message") if isinstance(payload, dict) else None
        msg = f"DGEG API error on {label} (HTTP {resp.status_code}): {detail or resp.reason or 'no details'}"
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            # A Retry-After too long to wait out ends up here; say so.
            msg += f"; the server asks to retry after {retry_after}s"
        raise DGEGError(msg)

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    def _get(self, endpoint: str, params: Mapping[str, str]) -> requests.Response:
        """
        This method sends one GET through the throttle, retrying 429, 5xx and dropped links.

        Each attempt waits on the shared throttle first. Waits double from
        ``backoff``; a numeric ``Retry-After`` on a 429 or 503 is honoured in
        full up to 120 s, and a longer one ends the retries at once.
        Redirects are not followed: the portal answers unknown paths with a 301
        to its HTML home page, which :meth:`_request` then reports as an error.

        Args:
            endpoint (str): The endpoint name, appended to the base URL.
            params (Mapping[str, str]): Query parameters.

        Returns:
            requests.Response: The answer, below HTTP 400 (a 301 included).

        Raises:
            DGEGError: For an HTTP error, once the retries are used up.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _check
        return self._send(
            "GET",
            endpoint,
            params=dict(params),
            label=endpoint,
            allow_redirects=False,
        )

    def _request(
        self, endpoint: str, params: Mapping[str, object] | None = None
    ) -> Any:  # ruff: ignore[any-type] - the payload shape depends on the endpoint
        """
        This method GETs an endpoint and unwraps the API's envelope.

        This is the single choke point for HTTP. It throttles and retries
        (every call goes to the API; nothing is stored on disk), and checks
        the answer:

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
        payload = self._fetch_envelope(endpoint, query)
        if payload.get("status") is True:
            return payload.get("resultado")
        if not _is_error(payload):
            return None
        message = str(payload.get("mensagem") or "no message")
        msg = f"DGEG API error on {endpoint}: {message}"
        raise DGEGError(msg)

    def _fetch_envelope(
        self, endpoint: str, query: Mapping[str, str]
    ) -> dict[str, Any]:
        """
        This method fetches one answer from the network and checks it is a JSON envelope.

        Args:
            endpoint (str): The endpoint name.
            query (Mapping[str, str]): Query parameters, already as strings.

        Returns:
            dict[str, Any]: The decoded envelope (``status`` may still be false).

        Raises:
            DGEGError: On an HTTP error (raised by :meth:`_check`), a non-JSON
                answer or a missing envelope.
        """
        resp = self._get(endpoint, query)
        try:
            payload: Any = resp.json()
        except ValueError:
            payload = None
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
        This method reads a catalogue endpoint once per process and memoises it.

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
        This method builds a two-column ``id``/``name`` frame from ``Id``/``Descritivo`` rows.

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
        This method lists the fuel types the portal reports prices for.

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
        This method lists the station brands.

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetMarcas"))

    def station_types(self) -> pd.DataFrame:
        """
        This method lists the station types (1 motorway, 2 hypermarket area, 3 other).

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetTiposPostos"))

    def districts(self) -> pd.DataFrame:
        """
        This method lists the 18 districts of mainland Portugal.

        Returns:
            pd.DataFrame: Columns ``id`` and ``name``, sorted by id.
        """
        return self._id_name_frame(self._catalogue("GetDistritos"))

    def municipalities(self, district: int | str | None = None) -> pd.DataFrame:
        """
        This method lists municipalities, nationally or within one district.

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
        This method returns the ``id``/``name`` catalogue used to resolve names of a kind.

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
        This method resolves ids and/or names to catalogue ids.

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
            list[int]: The ids, in input order, without duplicates; empty only
            for ``None``.

        Raises:
            ValueError: If a name matches nothing in the catalogue, if the
                selection is empty (the API would read that as no filter and
                send everything), or for ``True``, which the command line
                passes for an option without a value.
        """
        ids: list[int] = []
        folded: pd.Series[str] | None = None
        chosen = _as_list(values)
        if values is not None and not chosen:
            msg = f"An empty {kind} filter selects nothing; leave it out to get everything"
            raise ValueError(msg)
        for value in chosen:
            if isinstance(value, bool):
                msg = f"Expected a {kind} id or name, got {value}"
                raise ValueError(msg)  # ruff: ignore[type-check-without-type-error] - bad input is a ValueError here
            if isinstance(value, numbers.Integral) or (
                isinstance(value, str) and value.isdigit()
            ):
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
        This method resolves a filter that takes a single id (brand, station type, district).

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
        This method searches stations and their current prices, one row per station and fuel.

        Wraps ``PesquisarPostos`` and pages through every match (the API reports
        the total in each row's ``Quantidade``). Prices are parsed from text such
        as ``"1,959 €"`` to floats in euros; ``price_unit`` gives the unit the
        price is quoted per (``litro``, ``kg`` or ``m3``), taken from the price
        text when it carries one and from the fuel catalogue otherwise.

        Args:
            fuels (object): Fuel ids or names (``3201``, ``"Gasóleo simples"``,
                ``[3201, 2101]`` or ``"3201,2101"``); ``None`` for all fuels.
                An empty list or text is an error, here and in the other
                filters.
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
        This method turns raw ``PesquisarPostos`` rows into the tidy station frame.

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
        This method reads one station's details and price board (``GetDadosPosto``).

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
        This method returns one station's current price board as a DataFrame.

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
        This method downloads the daily national average prices (``PMD``).

        DGEG publishes, for each day and fuel, the mean price, the mean before
        discounts, a minimum and a maximum, the number of stations and a figure
        named ``DescPadrao``. The history starts on 2008-11-18 for the
        "especial" fuels (with ``num_stations`` 0 until 2009-12-21); "Gasóleo
        simples" and "Gasolina simples 95" start in spring 2015, with full
        coverage from 2015-06-01. The latest day is usually yesterday.

        ``mean_price`` is not a plain mean over stations: the portal says that
        it is weighted by the quantities sold in the last known period and
        includes discounts such as fleet cards. The minimum and the maximum
        leave discounts out, so ``mean_price`` can lie below ``min_price``.

        Three columns change their meaning on 28 September 2021. Up to the day
        before, ``price_std`` behaves like a standard deviation of the prices,
        and ``min_price`` and ``max_price`` are the mean before discounts minus
        and plus four times that figure (computed limits, not the prices of any
        station). From that day on ``price_std`` is not a standard deviation of
        the station prices, despite its name. It holds DGEG's ``DescPadrao``,
        which DGEG does not explain.

        The endpoint pages by date: a page of N holds N dates for every fuel
        asked for. Pages are fetched until one holds fewer than N dates or the
        API reports nothing found.

        Args:
            fuels (object): Fuel ids or names; ``None`` for every fuel. An
                empty list or text is an error.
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
            sorted by date and fuel (or the tidy shape). A figure DGEG did not
            publish for a day, which the API sends as ``0,000 €``, is NaN.
            Empty when nothing is published.

        Raises:
            ValueError: If ``start`` is after ``end`` or a date is malformed.
        """
        last = _to_date(end, dt.datetime.now(tz=dt.UTC).date())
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
        This method turns raw ``PMD`` rows into the tidy daily-average frame.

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
        frame = _mask_placeholders(frame)
        frame = frame.drop_duplicates(subset=["date", "fuel"])
        return frame.sort_values(["date", "fuel"]).reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # Writers
    # ------------------------------------------------------------------ #
    def _frame(self, dataset: str, kwargs: Mapping[str, Any]) -> pd.DataFrame:
        """
        This method fetches a named dataset by calling the method of the same name.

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
        This method fetches a dataset and writes it to a CSV file in one step.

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
        _write_whole(path, lambda part: frame.to_csv(part, index=False))
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_excel(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        This method fetches a dataset and writes it to an Excel (.xlsx) workbook in one step.

        Args:
            path (str | Path): Destination ``.xlsx`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        _write_excel(frame, path)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_parquet(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        This method fetches a dataset and writes it to a Parquet file in one step.

        Args:
            path (str | Path): Destination ``.parquet`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        _write_whole(path, lambda part: frame.to_parquet(part, index=False))
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    def to_json(
        self, path: str | Path, dataset: str = "stations", **kwargs: Any
    ) -> Path:
        """
        This method fetches a dataset and writes it as JSON records (ISO dates) in one step.

        Args:
            path (str | Path): Destination ``.json`` path.
            dataset (str): Which method to call (see :meth:`_frame`).
            **kwargs (Any): Arguments forwarded to that method.

        Returns:
            Path: The path written.
        """
        path = Path(path)
        frame = self._frame(dataset, kwargs)
        _write_whole(
            path,
            lambda part: frame.to_json(
                part, orient="records", date_format="iso", force_ascii=False
            ),
        )
        _log.info("Wrote %d rows to %s", len(frame), path)
        return path

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    def _fresh(
        self,
        dataset: str,
        kwargs: Mapping[str, Any],
        existing: pd.DataFrame | str | Path,
    ) -> pd.DataFrame:
        """
        This method fetches a dataset that :meth:`update_csv` can key, or refuses.

        Args:
            dataset (str): ``daily_averages``, ``stations`` or
                ``station_prices`` (dashes allowed).
            kwargs (Mapping[str, Any]): Arguments for that method.
            existing (pd.DataFrame | str | Path): The stored extract, which
                decides the days asked for of the daily averages.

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
        if dataset.replace("-", "_") == "daily_averages":
            spans = _stored_spans(existing)
            if spans:
                return self._fresh_averages(kwargs, spans)
        return self._frame(dataset, kwargs)

    def _fresh_averages(
        self, kwargs: Mapping[str, Any], spans: dict[str, tuple[dt.date, dt.date]]
    ) -> pd.DataFrame:
        """
        This method fetches the daily averages that a stored extract lacks or may see revised.

        Without ``start``, one request covers the days from
        :func:`_update_start` on. The fuels the extract does not hold, or holds
        only up to an earlier day, are then fetched from there. With ``start``
        nothing more is fetched and a warning names those fuels.

        Args:
            kwargs (Mapping[str, Any]): Arguments for :meth:`daily_averages`.
            spans (dict[str, tuple[dt.date, dt.date]]): The first and last
                stored day of each fuel.

        Returns:
            pd.DataFrame: The fetched frame, in the order of
            :meth:`daily_averages`.
        """
        options = dict(kwargs)
        fuels = options.get("fuels")
        # Resolved once: an iterator could not be read again.
        ids = None if fuels is None else self._resolve(fuels, "fuel")
        today = dt.datetime.now(tz=dt.UTC).date()
        end = _to_date(options.get("end"), today)
        given = options.get("start") is not None
        start = (
            _to_date(options["start"], end)
            if given
            else _update_start(spans, min(end, today))
        )
        options |= {"fuels": ids, "start": start}
        fresh = self._frame("daily_averages", options)
        names = {str(fuel) for fuel in fresh["fuel"]}
        if given:
            gaps = _gaps(names, spans, start)
            if gaps:
                _log.warning(
                    "start=%s leaves out earlier days that the stored extract may "
                    "lack: %s. To complete them, run once with start=%s",
                    start,
                    _gap_text(gaps),
                    min(gaps.values()),
                )
            return fresh
        if ids is not None and len(ids) > len(names):
            # A fuel with no recent row may still have earlier ones: for one that
            # DGEG stopped publishing, only the days after its last stored one
            # are asked for.
            catalogue = self.fuel_types()
            names |= set(catalogue.loc[catalogue["id"].isin(ids), "name"])
        return self._complete(fresh, _gaps(names, spans, start), options)

    def _complete(
        self, fresh: pd.DataFrame, gaps: dict[str, dt.date], options: Mapping[str, Any]
    ) -> pd.DataFrame:
        """
        This method adds the days before ``start`` that a stored extract lacks for some fuels.

        Args:
            fresh (pd.DataFrame): The rows from ``start`` on.
            gaps (dict[str, dt.date]): Fuel name to first missing day, from
                :func:`_gaps`.
            options (Mapping[str, Any]): The arguments ``fresh`` was fetched
                with.

        Returns:
            pd.DataFrame: ``fresh`` and the added rows, in the order of
            :meth:`daily_averages`.
        """
        if not gaps:
            return fresh
        catalogue = self.fuel_types()
        ids = dict(zip(catalogue["name"], catalogue["id"], strict=True))
        parts = [fresh]
        for first in sorted(set(gaps.values())):
            fuels = [
                int(ids[f]) for f, day in gaps.items() if day == first and f in ids
            ]
            if fuels:
                span = {"start": first, "end": options["start"] - dt.timedelta(days=1)}
                more = {**options, **span, "fuels": fuels}
                parts.append(self._frame("daily_averages", more))
        unknown = {fuel: day for fuel, day in gaps.items() if fuel not in ids}
        if unknown:
            _log.warning(
                "Earlier days not fetched, as the catalogue lacks the fuel: %s. To "
                "complete them, run once without fuels and with start=%s",
                _gap_text(unknown),
                min(unknown.values()),
            )
        parts = [part for part in parts if not part.empty] or [fresh]
        order = (
            ["fuel", "variable", "date"] if options.get("tidy") else ["date", "fuel"]
        )
        return pd.concat(parts).sort_values(order, ignore_index=True)

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        dataset: str = "daily_averages",
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method fetches only the rows missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`. Given what you
        already hold (a DataFrame or a CSV path), it fetches the dataset and
        returns only rows whose key is not stored yet, plus (with
        ``include_revisions``) rows whose values changed. See
        :meth:`update_csv` for the keys and for the days asked for of the
        daily averages.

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
        fresh = self._fresh(dataset, kwargs, existing)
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
        This method incrementally updates a CSV with new and revised rows.

        The first run (file missing or empty) writes everything it fetched. Later
        runs read the file, fetch the dataset, upsert on the row key, overwrite
        revised values, append new rows and keep the stored history the new
        pull no longer covers. If nothing changed the file is left untouched.
        The update is wrapkit's ``update_frame``: rows are sorted by the key
        with the time last, and the same extract has the same bytes on every
        run.

        Days asked for of ``daily_averages`` without ``start``: the first run
        takes the last 30 days only, so give it ``start`` for a longer file. A
        later run starts 30 days before the last stored day (however long ago
        that is), but not before the file's first day. Fuels the file does not
        hold yet are fetched from the file's first day, and fuels left out of
        recent runs from the day after their last one, in requests of their
        own. A ``start`` that is given is kept to; if it leaves such days out,
        a warning names the fuels.

        The file does not record the filters of ``stations``. Give the same
        ones at every run: a run with other filters, or none, adds the
        stations it finds to the file.

        Keys: ``date`` and ``fuel`` for ``daily_averages`` (a daily time
        series); ``station_id``, ``fuel`` and ``updated_at`` for ``stations``
        and ``station_prices``. Station prices are a live snapshot, so for them
        the file grows into a log of price changes: a station's new price
        (with a new ``updated_at``) is appended next to the old one. In the
        tidy shape the keys are the dimension columns plus ``date``
        (``variable`` too for daily averages). A CSV with other columns, such
        as one in the other shape (tidy or not) than this run asks for, raises
        ``wrapkit.incremental.SchemaChangeError`` (a :class:`ValueError`) and
        is left untouched.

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
        return _update_csv(Path(path), self._fresh(dataset, kwargs, path))
