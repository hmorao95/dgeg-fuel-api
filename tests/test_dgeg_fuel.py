"""Unit tests for :mod:`dgeg_fuel`.

The tests never touch the network: :class:`_FakeSession` stands in for
``requests.Session`` and answers each endpoint with synthetic payloads shaped
like the DGEG API's answers (made-up stations, brands and prices; see
``_SYNTHETIC`` below). One live smoke test, marked ``live``, is deselected by
default; run it with ``pytest -m live``.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import colorlog
import fire
import pandas as pd
import polars as pl
import pytest
import requests
from openpyxl import load_workbook
from wrapkit.http import Throttle

from dgeg_fuel import RATE_LIMIT, DGEGError, DGEGFuel, RateLimitError, Station, core

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# --------------------------------------------------------------------------- #
# Canned payloads: synthetic
# --------------------------------------------------------------------------- #
# _SYNTHETIC: these payloads copy the shape of the API's answers (field names,
# the success envelope, Portuguese price text such as "1,859 €", timestamps)
# but every station, brand, address, coordinate, logo file, count and price is
# made up. The ids of fuels, brands, districts and municipalities are kept as
# keys, with the API's fuel, station-type, district and municipality labels.


def _ok(result: object) -> dict[str, Any]:
    """Wrap a payload in the API's success envelope."""
    return {"status": True, "mensagem": "sucesso", "resultado": result, "token": None}


_NONE_FOUND = {
    "status": False,
    "mensagem": "Nenhum preço encontrado.",
    "resultado": None,
    "token": None,
}

_FUELS = [
    {
        "Descritivo": "Gasóleo simples",
        "UnidadeMedida": "litro",
        "fl_ViewWebSite": True,
        "fl_rodoviario": True,
        "fl_ativo": True,
        "BackGroundColor": None,
        "Id": 2101,
    },
    {
        "Descritivo": "Gasóleo de aquecimento",
        "UnidadeMedida": "litro",
        "fl_ViewWebSite": True,
        "fl_rodoviario": False,
        "fl_ativo": True,
        "BackGroundColor": None,
        "Id": 2155,
    },
    {
        "Descritivo": "Gasolina simples 95",
        "UnidadeMedida": "litro",
        "fl_ViewWebSite": True,
        "fl_rodoviario": True,
        "fl_ativo": True,
        "BackGroundColor": None,
        "Id": 3201,
    },
    {
        "Descritivo": "GNC (gás natural comprimido) - €/kg",
        "UnidadeMedida": "kg",
        "fl_ViewWebSite": True,
        "fl_rodoviario": True,
        "fl_ativo": True,
        "BackGroundColor": None,
        "Id": 1143,
    },
]
_BRANDS = [
    {"Descritivo": "MARCA A", "Id": 5},
    {"Descritivo": "MARCA B", "Id": 11},
    {"Descritivo": "MARCA C", "Id": 29},
    {"Descritivo": "MARCA D", "Id": 56},
]
_STATION_TYPES = [
    {"Descritivo": "Área comercial (Hipermercados)", "Id": 2},
    {"Descritivo": "Auto-estrada", "Id": 1},
    {"Descritivo": "Outro", "Id": 3},
]
_DISTRICTS = [
    {"Descritivo": "Aveiro", "Id": 1},
    {"Descritivo": "Lisboa", "Id": 11},
    {"Descritivo": "Porto", "Id": 13},
]
_MUNICIPALITIES = [
    {
        "Descritivo": "Oeiras",
        "IdDistrito": 11,
        "Distrito": {"Descritivo": "Lisboa", "Id": 11},
        "Id": 161,
    },
    {
        "Descritivo": "Lisboa",
        "IdDistrito": 11,
        "Distrito": {"Descritivo": "Lisboa", "Id": 11},
        "Id": 156,
    },
    {
        "Descritivo": "Porto",
        "IdDistrito": 13,
        "Distrito": {"Descritivo": "Porto", "Id": 13},
        "Id": 182,
    },
]

_STATION_ROWS = [
    {
        "Id": 10001,
        "Nome": "MARCA A Vila Teste",
        "TipoPosto": "Área comercial (Hipermercados)",
        "Municipio": "Oeiras",
        "Preco": "1,859 €",
        "Marca": "MARCA A",
        "Combustivel": "Gasolina simples 95",
        "DataAtualizacao": "2026-10-26 09:20",
        "Distrito": "Lisboa",
        "Morada": "Rua de Teste, Lote 1",
        "Localidade": "Vila Teste",
        "CodPostal": "1000-001",
        "Latitude": 38.71234,
        "Longitude": -9.30123,
        "Quantidade": 3,
    },
    {
        "Id": 10002,
        "Nome": "MARCA D Vila Teste",
        "TipoPosto": "Outro",
        "Municipio": "Oeiras",
        "Preco": "1,869 €",
        "Marca": "MARCA D",
        "Combustivel": "Gasolina simples 95",
        "DataAtualizacao": "2026-10-26 09:35",
        "Distrito": "Lisboa",
        "Morada": "Avenida Exemplo, 10A",
        "Localidade": "Vila Teste",
        "CodPostal": "1000-002",
        "Latitude": 38.72345,
        "Longitude": -9.29876,
        "Quantidade": 3,
    },
    {
        "Id": 10001,
        "Nome": "MARCA A Vila Teste",
        "TipoPosto": "Área comercial (Hipermercados)",
        "Municipio": "Oeiras",
        "Preco": "2,049 €",
        "Marca": "MARCA A",
        "Combustivel": "Gasóleo simples",
        "DataAtualizacao": "2026-10-26 09:20",
        "Distrito": "Lisboa",
        "Morada": "Rua de Teste, Lote 1",
        "Localidade": "Vila Teste",
        "CodPostal": "1000-001",
        "Latitude": 38.71234,
        "Longitude": -9.30123,
        "Quantidade": 3,
    },
]

_STATION_DETAIL = {
    "Nome": "MARCA A Vila Teste",
    "Marca": "MARCA A",
    "Utilizacao": "Pública",
    "TipoPosto": "Área comercial (Hipermercados)",
    "Morada": {
        "Distrito": "Lisboa",
        "Municipio": "Oeiras",
        "Morada": "Rua de Teste, Lote 1",
        "Localidade": "Vila Teste",
        "CodPostal": "1000-001",
        "Latitude": 38.71234,
        "Longitude": -9.30123,
        "Sentido": None,
    },
    "HorarioPosto": {
        "DiasUteis": "Aberto 24 horas",
        "Sabado": "Aberto 24 horas",
        "Domingo": "Aberto 24 horas",
        "Feriado": "Aberto 24 horas",
    },
    "Servicos": [
        {"Descritivo": "Calibragem de pneus", "FicheiroLogo": "servico_1.gif"}
    ],
    "MeiosPagamento": [{"Descritivo": "Dinheiro", "FicheiroLogo": "pagamento_1.gif"}],
    "Combustiveis": [
        {
            "TipoCombustivel": "Gasóleo simples",
            "Preco": "2,049 €/litro",
            "DataAtualizacao": "2026-10-26 09:20",
        },
        {
            "TipoCombustivel": "Gasolina simples 95",
            "Preco": "1,859 €/litro",
            "DataAtualizacao": "2026-10-26 09:20",
        },
        {
            "TipoCombustivel": "GNC (gás natural comprimido) - €/kg",
            "Preco": "1,998 €/kg",
            "DataAtualizacao": "2026-10-26 04:35",
        },
    ],
    "OutrosServicos": None,
    "Observacoes": "-",
}
_UNKNOWN_STATION = dict.fromkeys(_STATION_DETAIL, None) | {"Observacoes": "-"}


def _pmd_row(day: str, fuel: str, mean: str) -> dict[str, Any]:
    """Return one PMD row shaped like the API's."""
    return {
        "Data": day,
        "TipoCombustivel": fuel,
        "UnidadeMedida": "litro",
        "NumPostos": 1500,
        "PrecoMedio": f"{mean} €",
        "PrecoMedioSDesc": "1,999 €",
        "DescPadrao": "0,051 €",
        "PrecoMin": "1,701 €",
        "PrecoMax": "2,301 €",
        "PrecoMedioC4": f"{mean}3 €",
    }


# Three days, two fuels: with a page size of 2 dates this takes two pages.
_PMD_PAGES = {
    "1": [
        _pmd_row("2026-10-23", "Gasóleo simples", "1,975"),
        _pmd_row("2026-10-23", "Gasolina simples 95", "1,894"),
        _pmd_row("2026-10-24", "Gasóleo simples", "1,974"),
        _pmd_row("2026-10-24", "Gasolina simples 95", "1,892"),
    ],
    "2": [
        _pmd_row("2026-10-25", "Gasóleo simples", "1,974"),
        _pmd_row("2026-10-25", "Gasolina simples 95", "1,891"),
    ],
}

# --------------------------------------------------------------------------- #
# A fake requests.Session
# --------------------------------------------------------------------------- #


class _FakeResponse:
    """The parts of ``requests.Response`` the client reads."""

    def __init__(
        self,
        status_code: int,
        body: object,
        content_type: str = "application/json; charset=utf-8",
        headers: dict[str, str] | None = None,
    ) -> None:
        """Store the status, the body (JSON-able or raw text), its type and headers."""
        self.status_code = status_code
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.headers = {"Content-Type": content_type, **(headers or {})}
        self.reason = "Bad Request" if status_code >= 400 else "OK"

    def json(self) -> Any:  # ruff: ignore[any-type] - mirrors requests.Response.json
        """Decode the body, raising ``ValueError`` like requests does."""
        return json.loads(self.text)


def _default_routes() -> dict[str, Callable[[dict[str, str]], _FakeResponse]]:
    """Answer every endpoint the way the real API did."""

    def stations(params: dict[str, str]) -> _FakeResponse:
        # Two rows per page; filter on fuel ids like the API does.
        rows = _STATION_ROWS
        if params.get("idsTiposComb") == "2101":
            rows = [
                r | {"Quantidade": 1}
                for r in rows
                if r["Combustivel"] == "Gasóleo simples"
            ]
        if params.get("idMarca") == "99":
            return _FakeResponse(
                200, {**_NONE_FOUND, "mensagem": "Nenhum posto encontrado."}
            )
        size = int(params["qtdPorPagina"])
        start = (int(params["pagina"]) - 1) * size
        page = rows[start : start + size]
        return _FakeResponse(
            200,
            _ok(page)
            if page
            else {**_NONE_FOUND, "mensagem": "Nenhum posto encontrado."},
        )

    def detail(params: dict[str, str]) -> _FakeResponse:
        if params["id"] == "10001":
            return _FakeResponse(200, _ok(_STATION_DETAIL))
        return _FakeResponse(200, _ok(_UNKNOWN_STATION))

    def municipalities(params: dict[str, str]) -> _FakeResponse:
        wanted = params.get("idDistrito")
        rows = [
            m for m in _MUNICIPALITIES if not wanted or str(m["IdDistrito"]) == wanted
        ]
        return _FakeResponse(200, _ok(rows))

    def pmd(params: dict[str, str]) -> _FakeResponse:
        rows = _PMD_PAGES.get(params["pagina"])
        return _FakeResponse(200, _ok(rows) if rows else _NONE_FOUND)

    return {
        "GetTiposCombustiveis": lambda _p: _FakeResponse(200, _ok(_FUELS)),
        "GetMarcas": lambda _p: _FakeResponse(200, _ok(_BRANDS)),
        "GetTiposPostos": lambda _p: _FakeResponse(200, _ok(_STATION_TYPES)),
        "GetDistritos": lambda _p: _FakeResponse(200, _ok(_DISTRICTS)),
        "GetMunicipios": municipalities,
        "PesquisarPostos": stations,
        "GetDadosPosto": detail,
        "PMD": pmd,
    }


class _FakeSession:
    """Serve canned responses by endpoint and record every request."""

    def __init__(
        self, routes: dict[str, Callable[[dict[str, str]], _FakeResponse]] | None = None
    ) -> None:
        """Keep the routing table: endpoint name -> handler of the query."""
        self.routes = routes or _default_routes()
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, params: dict[str, str], **_kwargs: Any) -> _FakeResponse:
        """Dispatch on the endpoint name; unknown paths get the HTML redirect."""
        endpoint = url.removeprefix(core._BASE_URL)
        self.calls.append((endpoint, params))
        handler = self.routes.get(endpoint)
        if handler is None:
            return _FakeResponse(301, "<html>Moved</html>", "text/html")
        return handler(params)


def _client(
    routes: dict[str, Callable[[dict[str, str]], _FakeResponse]] | None = None,
) -> tuple[DGEGFuel, _FakeSession]:
    """Build a client wired to a fake session (no throttle)."""
    session = _FakeSession(routes)
    client = DGEGFuel(
        backoff=0.0,
        session=cast("requests.Session", session),
    )
    # Tests of other behaviour do not sleep; the throttle tests use a real one.
    client.throttle = Throttle()
    return client, session


def _endpoints(session: _FakeSession) -> list[str]:
    """Return the endpoints a fake session was asked for, in order."""
    return [endpoint for endpoint, _ in session.calls]


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,859 €", (1.859, None)),
        ("2,049 €/litro", (2.049, "litro")),
        ("3,024 €/kg", (3.024, "kg")),
        ("1.234,5 €", (1234.5, None)),
        ("0.5", (0.5, None)),
        ("-", (None, None)),
        ("1,2,3 €", (None, None)),
        (None, (None, None)),
        ("", (None, None)),
    ],
)
def test_parse_price(text: object, expected: tuple[float | None, str | None]) -> None:
    """Portuguese price text becomes a float in euros and a unit."""
    assert core._parse_price(text) == expected


def test_normalise_ignores_case_accents_and_spaces() -> None:
    """Names match regardless of case, accents and repeated spaces."""
    assert core._normalise("  GASOLEO   simples ") == core._normalise("Gasóleo simples")


def test_as_list_flattens_fire_shapes() -> None:
    """Scalars, comma-separated strings and tuples all become flat lists."""
    assert core._as_list(None) == []
    assert core._as_list(3201) == [3201]
    assert core._as_list("3201, 2101,") == ["3201", "2101"]
    assert core._as_list((3201, "Gasóleo simples")) == [3201, "Gasóleo simples"]


def test_to_date() -> None:
    """Dates parse from ISO text, pass through, and reject garbage."""
    default = dt.date(2026, 1, 1)
    assert core._to_date(None, default) == default
    assert core._to_date("2026-10-19", default) == dt.date(2026, 10, 19)
    assert core._to_date(
        dt.datetime(2026, 2, 3, 4, 5, tzinfo=dt.UTC), default
    ) == dt.date(2026, 2, 3)
    assert core._to_date(dt.date(2025, 5, 6), default) == dt.date(2025, 5, 6)
    with pytest.raises(ValueError, match="ISO date"):
        core._to_date("19/10/2026", default)


# --------------------------------------------------------------------------- #
# The _request choke point
# --------------------------------------------------------------------------- #


def test_default_session_sends_honest_user_agent() -> None:
    """A client-built session names this package and its home page."""
    client = DGEGFuel()
    agent = str(client.session.headers["User-Agent"])
    assert agent.startswith("dgeg-fuel-api/")
    assert agent.endswith("(+https://github.com/hmorao95/dgeg-fuel-api)")
    assert "Mozilla" not in agent
    assert not hasattr(client, "cache_dir")


def test_request_unwraps_envelope_and_no_result() -> None:
    """``resultado`` comes back; "Nenhum ..." becomes ``None``."""
    client, _ = _client()
    assert client._request("GetDistritos") == _DISTRICTS
    assert client._request("PMD", {"pagina": 99}) is None


def test_request_raises_on_status_false() -> None:
    """A false status with any other message raises DGEGError."""
    routes: dict[str, Callable[[dict[str, str]], _FakeResponse]] = {
        "X": lambda _p: _FakeResponse(
            200, {"status": False, "mensagem": "Erro interno", "resultado": None}
        )
    }
    client, _ = _client(routes=routes)
    with pytest.raises(DGEGError, match="Erro interno"):
        client._request("X")


def test_request_raises_on_html_redirect() -> None:
    """Unknown paths answer with an HTML 301, reported as non-JSON."""
    client, _ = _client()
    with pytest.raises(DGEGError, match="non-JSON answer for Nope"):
        client._request("Nope")


def test_request_raises_on_http_error_with_message() -> None:
    """An HTTP 400 carries the API's ``Message`` into the error."""
    routes: dict[str, Callable[[dict[str, str]], _FakeResponse]] = {
        "GetDadosPosto": lambda _p: _FakeResponse(
            400, {"Message": "The request is invalid."}
        )
    }
    client, _ = _client(routes=routes)
    with pytest.raises(DGEGError, match=r"HTTP 400\): The request is invalid"):
        client._request("GetDadosPosto", {"id": "abc"})


def test_request_raises_on_json_without_envelope() -> None:
    """JSON lacking ``status`` is not a valid answer."""
    routes: dict[str, Callable[[dict[str, str]], _FakeResponse]] = {
        "X": lambda _p: _FakeResponse(200, {"Message": "odd"})
    }
    client, _ = _client(routes=routes)
    with pytest.raises(DGEGError, match="odd"):
        client._request("X")


def test_request_retries_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """5xx answers are retried with doubling waits, then succeed."""
    answers = [
        _FakeResponse(503, "busy", "text/plain"),
        _FakeResponse(502, "busy", "text/plain"),
        _FakeResponse(200, _ok([])),
    ]
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    client, session = _client(routes={"X": lambda _p: answers.pop(0)})
    client.backoff = 0.5
    assert client._request("X") == []
    assert len(session.calls) == 3
    assert sleeps == [0.5, 1.0]


def test_request_gives_up_after_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """A persistent 5xx surfaces as DGEGError once retries run out."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    client, session = _client(
        routes={"X": lambda _p: _FakeResponse(500, "boom", "text/plain")}
    )
    with pytest.raises(DGEGError, match="HTTP 500"):
        client._request("X")
    assert len(session.calls) == client.max_retries + 1


def test_every_request_goes_to_the_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is cached: a repeat request is sent again and nothing is written."""
    monkeypatch.chdir(tmp_path)
    client, session = _client()
    client._request("GetDistritos")
    client._request("GetDistritos")
    assert len(session.calls) == 2
    assert list(tmp_path.iterdir()) == []


def test_request_after_an_error_reply_asks_again() -> None:
    """After an API error reply, the next call asks the API again."""
    replies = [
        _FakeResponse(
            200, {"status": False, "mensagem": "Erro interno", "resultado": None}
        ),
        _FakeResponse(200, _ok(_DISTRICTS)),
    ]
    client, session = _client({"GetDistritos": lambda _p: replies.pop(0)})
    with pytest.raises(DGEGError, match="Erro interno"):
        client._request("GetDistritos")
    assert client._request("GetDistritos") == _DISTRICTS
    assert len(session.calls) == 2


def test_nothing_found_is_none_and_asked_again() -> None:
    """A "Nenhum ..." reply means None, and a repeat asks the API again."""
    empty = {"status": False, "mensagem": "Nenhum posto encontrado", "resultado": None}
    client, session = _client({"PesquisarPostos": lambda _p: _FakeResponse(200, empty)})
    assert client._request("PesquisarPostos") is None
    assert client._request("PesquisarPostos") is None
    assert len(session.calls) == 2


def test_rate_limit_is_one_request_per_second() -> None:
    """The enforced limit is one request per second, with its source."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source


@pytest.mark.parametrize("rps", [None, 0])
def test_default_rate_is_the_limit_and_cannot_be_disabled(rps: float | None) -> None:
    """``None`` and ``0`` mean the limit's rate, not "no throttle"."""
    client = DGEGFuel(requests_per_second=rps)
    assert client.throttle.interval == RATE_LIMIT.interval
    assert client.throttle.limit is RATE_LIMIT


def test_slower_rate_is_allowed() -> None:
    """A caller may space requests further apart."""
    assert DGEGFuel(requests_per_second=0.5).throttle.interval == pytest.approx(2.0)


def test_faster_rate_raises() -> None:
    """Asking for more than the limit fails at construction."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        DGEGFuel(requests_per_second=2.0)


def test_clients_share_one_budget() -> None:
    """Two clients draw on the same request history (one key per host)."""
    first, second = DGEGFuel(), DGEGFuel()
    assert first.throttle._state is second.throttle._state


def test_throttle_waits_between_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client sleeps out the rest of the one-second interval."""
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    client = DGEGFuel(session=cast("requests.Session", _FakeSession()))
    monkeypatch.setattr(client.throttle._state, "last", 99.75)
    client._request("GetDistritos")
    assert sleeps == [0.75]


def _counting_throttle(client: DGEGFuel, monkeypatch: pytest.MonkeyPatch) -> list[None]:
    """Replace the client's throttle wait with a counter; return the tally."""
    waits: list[None] = []
    monkeypatch.setattr(client.throttle, "wait", lambda: waits.append(None))
    return waits


def test_every_request_waits_on_the_throttle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Catalogues, paged searches and paged averages each wait once per GET."""
    monkeypatch.setattr(core, "_STATION_PAGE", 2)
    monkeypatch.setattr(core, "_PMD_PAGE", 2)
    client, session = _client()
    client.throttle = DGEGFuel().throttle
    waits = _counting_throttle(client, monkeypatch)
    client.fuel_types()
    client.stations(fuels=3201)
    client.daily_averages([3201], start="2026-10-20", end="2026-10-24")
    assert len(session.calls) > 3
    assert len(waits) == len(session.calls)


def test_retries_wait_on_the_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every retry attempt waits its turn too."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    answers = [
        _FakeResponse(429, "slow down", "text/plain"),
        _FakeResponse(503, "busy", "text/plain"),
        _FakeResponse(200, _ok([])),
    ]
    client, session = _client(routes={"X": lambda _p: answers.pop(0)})
    client.throttle = DGEGFuel().throttle
    waits = _counting_throttle(client, monkeypatch)
    assert client._request("X") == []
    assert len(session.calls) == len(waits) == 3


def test_retry_after_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 429 with ``Retry-After`` waits as long as the server asks."""
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    answers = [
        _FakeResponse(429, "slow down", "text/plain", {"Retry-After": "45"}),
        _FakeResponse(200, _ok([])),
    ]
    client, _ = _client(routes={"X": lambda _p: answers.pop(0)})
    assert client._request("X") == []
    assert sleeps == [45.0]


def test_long_retry_after_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``Retry-After`` beyond 120 s ends the retries with a clear error."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    client, session = _client(
        routes={
            "X": lambda _p: _FakeResponse(
                429, "slow down", "text/plain", {"Retry-After": "3600"}
            )
        }
    )
    with pytest.raises(DGEGError, match=r"HTTP 429.*retry after 3600s"):
        client._request("X")
    assert len(session.calls) == 1


def test_dropped_connection_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """A connection error is retried like a 5xx."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    calls: list[int] = []

    def flaky(_p: dict[str, str]) -> _FakeResponse:
        calls.append(1)
        if len(calls) == 1:
            raise requests.ConnectionError
        return _FakeResponse(200, _ok([]))

    client, _ = _client(routes={"X": flaky})
    assert client._request("X") == []
    assert len(calls) == 2


# --------------------------------------------------------------------------- #
# Catalogues and name resolution
# --------------------------------------------------------------------------- #


def test_fuel_types() -> None:
    """Fuel types come back sorted by id with English columns and booleans."""
    client, _ = _client()
    frame = client.fuel_types()
    assert list(frame.columns) == [
        "id",
        "name",
        "unit",
        "show_on_website",
        "road_fuel",
        "active",
        "background_color",
    ]
    assert frame["id"].tolist() == [1143, 2101, 2155, 3201]
    assert not frame.loc[frame["id"] == 2155, "road_fuel"].item()
    assert frame.loc[frame["id"] == 1143, "unit"].item() == "kg"


def test_id_name_catalogues_are_memoised() -> None:
    """Brands, station types and districts are read once per client."""
    client, session = _client()
    assert client.brands()["name"].tolist() == [
        "MARCA A",
        "MARCA B",
        "MARCA C",
        "MARCA D",
    ]
    assert client.station_types()["id"].tolist() == [1, 2, 3]
    assert client.districts().loc[1, "name"] == "Lisboa"
    client.districts()
    assert _endpoints(session).count("GetDistritos") == 1


def test_municipalities_all_and_by_district_name() -> None:
    """All municipalities, or one district's, resolved from its name."""
    client, session = _client()
    everything = client.municipalities()
    assert len(everything) == 3
    assert list(everything.columns) == ["id", "name", "district_id", "district"]
    lisboa = client.municipalities("lisboa")
    assert set(lisboa["name"]) == {"Lisboa", "Oeiras"}
    assert session.calls[-1] == ("GetMunicipios", {"idDistrito": "11"})


def test_resolve_names_and_ids() -> None:
    """Ids pass through; names match case- and accent-insensitively."""
    client, session = _client()
    assert client._resolve([3201, "2101", "GASOLEO SIMPLES"], "fuel") == [3201, 2101]
    assert client._resolve(None, "fuel") == []
    assert client._resolve_one("marca c", "brand") == 29
    assert client._resolve_one(None, "brand") is None
    assert client._resolve_one("Auto-estrada", "station type") == 1
    assert _endpoints(session).count("GetTiposCombustiveis") == 1


def test_resolve_unknown_name_raises() -> None:
    """An unknown name raises a ValueError listing known names."""
    client, _ = _client()
    with pytest.raises(
        ValueError,
        match=r"Unknown fuel 'Hidrogénio'\. Known names include: .*Gasóleo simples",
    ):
        client._resolve("Hidrogénio", "fuel")


def test_resolve_one_rejects_several() -> None:
    """Single-valued filters reject more than one id."""
    client, _ = _client()
    with pytest.raises(ValueError, match="Expected one district"):
        client._resolve_one("1,11", "district")


# --------------------------------------------------------------------------- #
# Stations
# --------------------------------------------------------------------------- #


def test_stations_pages_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every page is fetched; prices, units and times are parsed."""
    monkeypatch.setattr(core, "_STATION_PAGE", 2)
    client, session = _client()
    frame = client.stations(
        fuels=["Gasolina simples 95", 2101], district="Lisboa", municipalities="Oeiras"
    )
    assert [p["pagina"] for e, p in session.calls if e == "PesquisarPostos"] == [
        "1",
        "2",
    ]
    query = next(p for e, p in session.calls if e == "PesquisarPostos")
    assert query["idsTiposComb"] == "3201,2101"
    assert query["idDistrito"] == "11"
    assert query["idsMunicipios"] == "161"
    assert not query["idMarca"]
    assert len(frame) == 3
    assert frame.columns[:8].tolist() == [
        "station_id",
        "name",
        "brand",
        "station_type",
        "fuel",
        "price",
        "price_unit",
        "updated_at",
    ]
    assert frame["price"].dtype == "float64"
    cheapest = frame[frame["fuel"] == "Gasolina simples 95"].iloc[0]
    assert cheapest["price"] == pytest.approx(1.859)
    assert cheapest["price_unit"] == "litro"
    assert cheapest["updated_at"] == pd.Timestamp("2026-10-26 09:20")
    assert frame["station_id"].dtype == "int64"


def test_stations_stops_at_quantidade() -> None:
    """A short page ends the loop without asking for another."""
    client, session = _client()
    frame = client.stations(fuels="Gasóleo simples")
    assert frame["fuel"].unique().tolist() == ["Gasóleo simples"]
    assert _endpoints(session).count("PesquisarPostos") == 1


def test_stations_municipality_names_without_district() -> None:
    """Without a district, municipality names resolve nationally."""
    client, session = _client()
    client.stations(municipalities=["Oeiras", "Porto"])
    query = next(p for e, p in session.calls if e == "PesquisarPostos")
    assert query["idsMunicipios"] == "161,182"


def test_stations_none_found_is_empty() -> None:
    """No station found yields an empty frame with the usual columns."""
    client, _ = _client()
    frame = client.stations(brand=99)
    assert frame.empty
    assert "price_unit" in frame.columns


# --------------------------------------------------------------------------- #
# One station
# --------------------------------------------------------------------------- #


def test_station_details() -> None:
    """GetDadosPosto becomes a Station with parsed prices."""
    client, _ = _client()
    info = client.station(10001)
    assert isinstance(info, Station)
    assert info.name == "MARCA A Vila Teste"
    assert info.municipality == "Oeiras"
    assert info.opening_hours["sunday"] == "Aberto 24 horas"
    assert info.services == ["Calibragem de pneus"]
    assert info.payment_methods == ["Dinheiro"]
    assert info.notes is None
    assert info.prices[2]["price"] == pytest.approx(1.998)
    assert info.prices[2]["price_unit"] == "kg"


def test_station_unknown_id_raises() -> None:
    """An all-null answer means the id does not exist."""
    client, _ = _client()
    with pytest.raises(ValueError, match="No station with id 1"):
        client.station(1)


def test_station_prices_frame() -> None:
    """The price board comes back as a tidy frame."""
    client, _ = _client()
    frame = client.station_prices(10001)
    assert frame.columns.tolist() == [
        "station_id",
        "fuel",
        "price",
        "price_unit",
        "updated_at",
    ]
    assert frame["price"].tolist() == pytest.approx([2.049, 1.859, 1.998])
    assert pd.api.types.is_datetime64_any_dtype(frame["updated_at"])


# --------------------------------------------------------------------------- #
# Daily averages
# --------------------------------------------------------------------------- #


def test_daily_averages_pages_by_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pages hold N dates; paging stops at a page with fewer."""
    monkeypatch.setattr(core, "_PMD_PAGE", 2)
    client, session = _client()
    frame = client.daily_averages(
        [3201, "Gasóleo simples"], start="2026-10-19", end=dt.date(2026, 10, 26)
    )
    pmd_calls = [p for e, p in session.calls if e == "PMD"]
    assert [p["pagina"] for p in pmd_calls] == ["1", "2"]
    assert pmd_calls[0]["dataIni"] == "2026-10-19"
    assert pmd_calls[0]["dataFim"] == "2026-10-26"
    assert pmd_calls[0]["idsTiposComb"] == "3201,2101"
    assert len(frame) == 6
    assert frame["date"].min() == pd.Timestamp("2026-10-23")
    assert frame["num_stations"].dtype == "int64"
    first = frame[frame["fuel"] == "Gasóleo simples"].iloc[0]
    assert first["mean_price"] == pytest.approx(1.975)
    assert first["mean_price_4dp"] == pytest.approx(1.9753)
    assert first["price_std"] == pytest.approx(0.051)
    assert first["mean_price_before_discount"] == pytest.approx(1.999)
    assert first["min_price"] == pytest.approx(1.701)
    assert first["max_price"] == pytest.approx(2.301)
    for col in core._PMD_PRICES:
        assert frame[col].dtype == "float64"


def test_daily_averages_stops_on_no_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """A full last page is followed by a "Nenhum" page, which ends the loop."""
    monkeypatch.setattr(core, "_PMD_PAGE", 1)
    routes = _default_routes()
    pages = {"1": [_pmd_row("2026-10-25", "Gasóleo simples", "1,974")]}
    routes["PMD"] = lambda p: _FakeResponse(
        200, _ok(pages[p["pagina"]]) if p["pagina"] in pages else _NONE_FOUND
    )
    client, session = _client(routes=routes)
    frame = client.daily_averages(2101, start="2026-10-25", end="2026-10-25")
    assert len(frame) == 1
    assert _endpoints(session).count("PMD") == 2


def test_daily_averages_defaults_and_empty() -> None:
    """Default range is the last 30 days; no rows gives an empty frame."""
    routes = _default_routes()
    routes["PMD"] = lambda _p: _FakeResponse(200, _NONE_FOUND)
    client, session = _client(routes=routes)
    frame = client.daily_averages()
    assert frame.empty
    assert "mean_price" in frame.columns
    query = session.calls[-1][1]
    span = dt.date.fromisoformat(query["dataFim"]) - dt.date.fromisoformat(
        query["dataIni"]
    )
    assert span.days == 30
    assert not query["idsTiposComb"]


def test_daily_averages_rejects_reversed_range() -> None:
    """A start after the end is a user error."""
    client, _ = _client()
    with pytest.raises(ValueError, match="after end"):
        client.daily_averages(start="2026-10-26", end="2026-10-01")


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #


def test_writers(tmp_path: Path) -> None:
    """Each writer fetches the named dataset and writes the file."""
    client, _ = _client()
    csv = client.to_csv(tmp_path / "s.csv", "stations", fuels=3201)
    assert pd.read_csv(csv)["price"].tolist() == pytest.approx([1.859, 1.869, 2.049])
    client.to_excel(tmp_path / "d.xlsx", "districts")
    client.to_parquet(
        tmp_path / "p.parquet", "daily-averages", start="2026-10-19", end="2026-10-26"
    )
    assert len(pd.read_parquet(tmp_path / "p.parquet")) == 4
    client.to_json(tmp_path / "f.json", "fuel_types")
    assert "Gasóleo simples" in (tmp_path / "f.json").read_text("utf-8")


def test_writers_reject_unknown_dataset(tmp_path: Path) -> None:
    """An unknown dataset name is a ValueError."""
    client, _ = _client()
    with pytest.raises(ValueError, match="Unknown dataset 'prices'"):
        client.to_csv(tmp_path / "x.csv", "prices")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> core._Cli:
    """A CLI facade over the fake API, run from a temporary directory."""
    monkeypatch.chdir(tmp_path)
    facade = core._Cli()
    facade._dgeg = _client()[0]
    return facade


def test_cli_catalogues(cli: core._Cli) -> None:
    """Catalogue commands print tables."""
    assert "Gasolina simples 95" in fire.Fire(cli, command=["fuel-types"])
    assert "MARCA C" in fire.Fire(cli, command=["brands"])
    assert "Auto-estrada" in fire.Fire(cli, command=["station-types"])
    assert "Porto" in fire.Fire(cli, command=["districts"])
    out = fire.Fire(cli, command=["municipalities", "--district", "Lisboa"])
    assert "Oeiras" in out
    assert "Porto" not in out


def test_cli_stations_and_outputs(cli: core._Cli, tmp_path: Path) -> None:
    """The stations command prints or writes every format under outputs/."""
    out = fire.Fire(
        cli,
        command=[
            "stations",
            "--fuels",
            "Gasóleo simples",
            "--municipalities",
            "Oeiras",
        ],
    )
    assert "2.049" in out
    for name in ("s.csv", "s.xlsx", "s.parquet", "s.json"):
        message = fire.Fire(
            cli, command=["stations", "--fuels", "3201,2101", "--out", name]
        )
        assert message.startswith("Wrote ")
        assert (tmp_path / "outputs" / name).exists()
    assert fire.Fire(cli, command=["stations", "--brand", "99"]) == "No rows."
    nested = tmp_path / "sub" / "x.csv"
    nested.parent.mkdir()
    fire.Fire(cli, command=["districts", "--out", str(nested)])
    assert nested.exists()


_FORMULA = '=HYPERLINK("http://x","y")'


def _formula_frame(**_kwargs: Any) -> pd.DataFrame:
    """Stand in for a dataset: formula-like text in a value and a header."""
    return pd.DataFrame({"=1+1": [_FORMULA], "value": [1.5]})


def _assert_formulas_are_text(path: Path) -> None:
    """Check the workbook stores the formula-like text as text, not formulas."""
    sheet = load_workbook(path)["Sheet1"]
    header, cell = sheet["A1"], sheet["A2"]
    assert (header.value, header.data_type) == ("=1+1", "s")
    assert (cell.value, cell.data_type) == (_FORMULA, "s")
    assert sheet["B1"].value == "value"
    assert sheet.max_column == 2


def test_to_excel_writes_formulas_as_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """to_excel stores text starting with ``=``, header included, as text."""
    client, _ = _client()
    monkeypatch.setattr(client, "districts", _formula_frame)
    _assert_formulas_are_text(client.to_excel(tmp_path / "f.xlsx", "districts"))


def test_cli_writes_excel_formulas_as_text(
    cli: core._Cli, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``--out x.xlsx`` stores text starting with ``=`` as text."""
    monkeypatch.setattr(cli._dgeg, "districts", _formula_frame)
    fire.Fire(cli, command=["districts", "--out", "f.xlsx"])
    _assert_formulas_are_text(tmp_path / "outputs" / "f.xlsx")


def test_to_excel_rejects_non_excel_suffix(tmp_path: Path) -> None:
    """A ``.xls`` or ``.csv`` name is refused, as pandas refused it, not written."""
    client, _ = _client()
    for name in ("f.xls", "f.csv"):
        with pytest.raises(ValueError, match="No engine for filetype"):
            client.to_excel(tmp_path / name, "districts")
        assert not (tmp_path / name).exists()


def test_cli_station(cli: core._Cli, tmp_path: Path) -> None:
    """The station command prints details and the price board, or writes the board."""
    out = fire.Fire(cli, command=["station", "10001"])
    assert out.startswith("MARCA A Vila Teste (MARCA A")
    assert "Calibragem de pneus" in out
    assert "1.998" in out
    fire.Fire(cli, command=["station", "10001", "--out", "board.csv"])
    assert pd.read_csv(tmp_path / "outputs" / "board.csv")[
        "station_id"
    ].unique().tolist() == [10001]


def test_cli_daily_averages(cli: core._Cli) -> None:
    """The daily-averages command prints the national averages."""
    out = fire.Fire(
        cli,
        command=[
            "daily-averages",
            "--fuels",
            "2101",
            "--start",
            "2026-10-19",
            "--end",
            "2026-10-26",
        ],
    )
    assert "2026-10-24" in out
    assert "mean_price" in out


def test_main_turns_errors_into_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Expected errors print one line and exit with code 1."""

    def boom(*_a: Any, **_k: Any) -> None:
        msg = "Unknown fuel 'x'"
        raise ValueError(msg)

    monkeypatch.setattr(fire, "Fire", boom)
    with pytest.raises(SystemExit) as exc:
        core.main()
    assert exc.value.code == 1
    assert capsys.readouterr().err.strip() == "Error: Unknown fuel 'x'"


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #


@pytest.fixture(autouse=True)
def _reset_package_logger() -> Iterator[None]:
    """Undo any CLI logging setup a test made, so tests stay independent."""
    yield
    log = logging.getLogger("dgeg_fuel")
    for handler in list(log.handlers):
        if getattr(handler, core._CLI_HANDLER_FLAG, False):
            log.removeHandler(handler)
            handler.close()
    log.setLevel(logging.NOTSET)


def test_request_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Each request and its status are logged at DEBUG, without blank filters."""
    client, _ = _client()
    with caplog.at_level(logging.DEBUG, logger="dgeg_fuel"):
        client._request("GetMunicipios", {"idDistrito": 11, "x": None})
    assert "GET GetMunicipios idDistrito=11" in caplog.text
    assert "x=" not in caplog.text
    assert "HTTP 200 for GetMunicipios" in caplog.text


def test_retry_is_logged_as_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A retried 5xx answer is logged at WARNING with the wait."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    answers = [_FakeResponse(503, "busy", "text/plain"), _FakeResponse(200, _ok([]))]
    client, _ = _client(routes={"X": lambda _p: answers.pop(0)})
    with caplog.at_level(logging.WARNING, logger="dgeg_fuel"):
        client._request("X")
    assert "Retrying GET X in 0.0s (attempt 2/4): HTTP 503" in caplog.text


def test_fetch_summaries_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Station searches and daily averages log each page and a summary."""
    monkeypatch.setattr(core, "_STATION_PAGE", 2)
    monkeypatch.setattr(core, "_PMD_PAGE", 2)
    client, _ = _client()
    with caplog.at_level(logging.DEBUG, logger="dgeg_fuel"):
        client.stations()
        client.daily_averages(start="2026-10-23", end="2026-10-25")
    assert "PesquisarPostos: page 2, 1 rows (3 of 3 so far)" in caplog.text
    assert "Fetched 3 station prices in 2 page(s)" in caplog.text
    assert "PMD: page 2, 2 rows (6 so far)" in caplog.text
    assert (
        "Fetched 6 daily averages (2026-10-23 to 2026-10-25) in 2 page(s)"
        in caplog.text
    )


def test_writers_log_rows_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Every export logs how many rows went where."""
    client, _ = _client()
    path = tmp_path / "d.csv"
    with caplog.at_level(logging.INFO, logger="dgeg_fuel"):
        client.to_csv(path, "districts")
    assert f"Wrote 3 rows to {path}" in caplog.text


def test_configure_logging_rejects_unknown_level() -> None:
    """A misspelled level is a clear error, not a silent default."""
    with pytest.raises(ValueError, match="log_level must be one of"):
        core._configure_logging("loud")


def test_configure_logging_does_not_stack_handlers() -> None:
    """Reconfiguring replaces the CLI handlers instead of adding more."""
    core._configure_logging("INFO")
    core._configure_logging("DEBUG")
    log = logging.getLogger("dgeg_fuel")
    ours = [h for h in log.handlers if getattr(h, core._CLI_HANDLER_FLAG, False)]
    assert len(ours) == 1
    assert log.level == logging.DEBUG


def test_configure_logging_console_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Console log lines go to stderr so stdout stays pipeable."""
    core._configure_logging("INFO")
    logging.getLogger("dgeg_fuel").info("hello from the log")
    captured = capsys.readouterr()
    assert "hello from the log" in captured.err
    assert "hello from the log" not in captured.out


def _raise_runtime_error(msg: str) -> None:
    """Raise a ``RuntimeError`` (gives the log a real traceback)."""
    raise RuntimeError(msg)


def test_log_file_tracebacks_have_no_color(tmp_path: Path) -> None:
    """A traceback colored on the console is written to the file as plain text."""
    log_file = tmp_path / "color.log"
    core._configure_logging("DEBUG", str(log_file))
    log = logging.getLogger("dgeg_fuel")
    for handler in log.handlers:
        # Force the console's colors on even though stderr is not a terminal.
        if isinstance(handler.formatter, colorlog.ColoredFormatter):
            handler.formatter.force_color = True
    with pytest.raises(RuntimeError) as info:
        _raise_runtime_error("kaboom")
    log.debug("Command failed", exc_info=(info.type, info.value, info.tb))
    text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: kaboom" in text
    assert "\x1b[" not in text


def test_configure_logging_file_gets_debug(tmp_path: Path) -> None:
    """The log file records DEBUG lines even when the console is quieter."""
    log_file = tmp_path / "run.log"
    core._configure_logging("WARNING", str(log_file))
    logging.getLogger("dgeg_fuel").debug("detail for the file")
    text = log_file.read_text(encoding="utf-8")
    assert "dgeg_fuel - DEBUG - detail for the file" in text


@pytest.mark.parametrize(
    "command",
    [
        ["--log-level", "info", "districts"],
        ["districts", "--log-level", "info"],
    ],
)
def test_cli_log_level_flag(
    command: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--log-level works before or after the subcommand."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "DGEGFuel", lambda: _client()[0])
    out = fire.Fire(core._Cli, command=command)
    assert "Porto" in out
    assert logging.getLogger("dgeg_fuel").level == logging.INFO
    # Log lines never land on stdout.
    assert "INFO" not in capsys.readouterr().out


def test_cli_bare_log_file_goes_to_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare --log-file name is written under outputs/."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "DGEGFuel", lambda: _client()[0])
    fire.Fire(core._Cli, command=["districts", "--log-file", "run.log"])
    text = (tmp_path / "outputs" / "run.log").read_text(encoding="utf-8")
    assert "GET GetDistritos" in text


def test_main_writes_traceback_to_log_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On an expected error the log file keeps the full traceback."""
    log_file = tmp_path / "dgeg.log"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "DGEGFuel", lambda: _client()[0])
    monkeypatch.setattr(
        sys, "argv", ["dgeg-fuel", "--log-file", str(log_file), "station", "1"]
    )
    with pytest.raises(SystemExit):
        core.main()
    text = log_file.read_text(encoding="utf-8")
    assert "Command failed" in text
    assert "Traceback" in text


# --------------------------------------------------------------------------- #
# Metadata
# --------------------------------------------------------------------------- #


def test_version_matches_citation_and_readme() -> None:
    """pyproject.toml, CITATION.cff and the README citation agree on the version."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    readme = (root / "README.md").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
    assert f"*dgeg-fuel-api* (version {version})" in readme


# --------------------------------------------------------------------------- #
# Live smoke test (opt in with -m live)
# --------------------------------------------------------------------------- #


@pytest.mark.live
def test_live_smoke() -> None:
    """The real API answers the catalogues, a station search and the averages."""
    client = DGEGFuel()
    fuels = client.fuel_types()
    assert {3201, 2101} <= set(fuels["id"])
    oeiras = client.stations(
        fuels="Gasóleo simples", district="Lisboa", municipalities="Oeiras"
    )
    assert not oeiras.empty
    assert oeiras["price"].between(0.5, 5).all()
    end = dt.datetime.now(tz=dt.UTC).date()
    pmd = client.daily_averages(
        [3201, 2101], start=end - dt.timedelta(days=10), end=end
    )
    assert set(pmd["fuel"]) == {"Gasolina simples 95", "Gasóleo simples"}
    assert pmd["num_stations"].min() > 1000
    first = client.daily_averages(
        start=core.EARLIEST_DAILY_AVERAGE, end=core.EARLIEST_DAILY_AVERAGE
    )
    assert not first.empty


# --------------------------------------------------------------------------- #
# Tidy output, polars and incremental updates
# --------------------------------------------------------------------------- #


def _string_dtyped(frame: pd.DataFrame, columns: list[str]) -> bool:
    """Return whether every named column has the pandas string dtype."""
    return all(isinstance(frame[c].dtype, pd.StringDtype) for c in columns)


def test_tidy_daily_averages_melts_measures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Daily averages: one row per date, fuel and measure (``variable``)."""
    monkeypatch.setattr(core, "_PMD_PAGE", 2)
    client, _ = _client()
    frame = client.daily_averages(start="2026-10-19", end="2026-10-26", tidy=True)
    assert frame.columns.tolist() == ["date", "fuel", "variable", "value", "unit"]
    assert frame["date"].dtype == "datetime64[ns]"
    assert frame["value"].dtype == "float64"
    assert _string_dtyped(frame, ["fuel", "variable", "unit"])
    # 3 days x 2 fuels x 7 measures.
    assert len(frame) == 3 * 2 * len(core._PMD_MEASURES)
    assert set(frame["variable"]) == set(core._PMD_MEASURES)
    # Sorted by the dimensions, then date.
    order = ["fuel", "variable", "date"]
    expected = frame.sort_values(order, kind="stable").reset_index(drop=True)
    pd.testing.assert_frame_equal(frame, expected)
    stations = frame[frame["variable"] == "num_stations"]
    assert stations["unit"].isna().all()
    assert stations["value"].eq(1500.0).all()
    mean = frame[
        (frame["variable"] == "mean_price") & (frame["fuel"] == "Gasóleo simples")
    ]
    assert mean["unit"].unique().tolist() == ["EUR/litro"]
    assert mean["value"].iloc[0] == pytest.approx(1.975)


def test_tidy_stations_and_station_prices() -> None:
    """Station prices: date is updated_at; station_id and fuel identify."""
    client, _ = _client()
    frame = client.stations(tidy=True)
    assert frame.columns.tolist() == ["date", "station_id", "fuel", "value", "unit"]
    assert frame["date"].dtype == "datetime64[ns]"
    assert _string_dtyped(frame, ["station_id", "fuel", "unit"])
    assert frame["station_id"].tolist() == ["10001", "10001", "10002"]
    assert frame["unit"].tolist() == ["EUR/litro"] * 3
    assert frame["date"].iloc[0] == pd.Timestamp("2026-10-26 09:20")
    board = client.station_prices(10001, tidy=True)
    # Sorted by fuel: "GNC ..." sorts before "Gasóleo ..." (upper-case N).
    assert board["unit"].tolist() == ["EUR/kg", "EUR/litro", "EUR/litro"]
    # The default output is unchanged.
    assert "price" in client.stations().columns


def test_tidy_missing_unit_is_na() -> None:
    """A price with no unit gets <NA>."""
    frame = pd.DataFrame(
        {
            "station_id": [1],
            "fuel": ["x"],
            "price": [1.0],
            "price_unit": [None],
            "updated_at": [pd.Timestamp("2026-01-01")],
        }
    )
    assert core._tidy_prices(frame)["unit"].isna().all()


def test_as_polars(monkeypatch: pytest.MonkeyPatch) -> None:
    """as_polars gives polars frames with the same columns, tidy or not."""
    client, _ = _client()
    frame = client.stations(as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.columns == client.stations().columns.tolist()
    tidy = client.daily_averages(
        start="2026-10-19", end="2026-10-26", tidy=True, as_polars=True
    )
    assert isinstance(tidy, pl.DataFrame)
    assert tidy.columns == ["date", "fuel", "variable", "value", "unit"]
    board = client.station_prices(10001, as_polars=True)
    assert isinstance(board, pl.DataFrame)

    monkeypatch.setitem(sys.modules, "polars", None)
    with pytest.raises(ImportError, match=r"dgeg-fuel-api\[polars\]"):
        client.stations(as_polars=True)


def test_writers_take_tidy_but_not_polars(tmp_path: Path) -> None:
    """Tidy flows through the writers; as_polars is refused there."""
    client, _ = _client()
    path = client.to_parquet(tmp_path / "t.parquet", "stations", tidy=True)
    pd.testing.assert_frame_equal(pd.read_parquet(path), client.stations(tidy=True))
    with pytest.raises(ValueError, match="as_polars"):
        client.to_csv(tmp_path / "x.csv", "stations", as_polars=True)


def _pmd_routes(pages: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Routes whose PMD endpoint serves ``pages``."""
    routes = _default_routes()
    routes["PMD"] = lambda p: _FakeResponse(
        200, _ok(pages[p["pagina"]]) if p["pagina"] in pages else _NONE_FOUND
    )
    return routes


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_daily_averages(tmp_path: Path, tidy: bool) -> None:
    """First run, append-only-new, revision overwrite, idempotent rerun."""
    csv = tmp_path / "pmd.csv"
    day1 = [_pmd_row("2026-10-23", "Gasóleo simples", "1,975")]
    client, _ = _client(routes=_pmd_routes({"1": day1}))
    first = client.update_csv(csv, "daily_averages", tidy=tidy)
    assert len(first) == (len(core._PMD_MEASURES) if tidy else 1)

    # A new day, plus a revised mean price for the stored day.
    day2 = [
        _pmd_row("2026-10-23", "Gasóleo simples", "1,985"),
        _pmd_row("2026-10-24", "Gasóleo simples", "1,974"),
    ]
    client, _ = _client(routes=_pmd_routes({"1": day2}))
    changed = client.update_csv(csv, "daily-averages", tidy=tidy)
    # Untidy: 1 revised row + 1 new row. Tidy: mean_price and mean_price_4dp
    # revised on the 23rd + every measure of the 24th.
    assert len(changed) == (2 + len(core._PMD_MEASURES) if tidy else 2)
    stored = pd.read_csv(csv)
    assert len(stored) == (2 * len(core._PMD_MEASURES) if tidy else 2)
    if tidy:
        rev = stored[
            (stored["date"] == "2026-10-23") & (stored["variable"] == "mean_price")
        ]
        assert rev["value"].item() == pytest.approx(1.985)
    else:
        assert stored["mean_price"].tolist() == pytest.approx([1.985, 1.974])
        assert stored["num_stations"].dtype == "int64"

    before = csv.read_bytes()
    assert client.update_csv(csv, "daily_averages", tidy=tidy).empty
    assert csv.read_bytes() == before

    # A later pull covering only the 24th keeps the 23rd's history.
    client, _ = _client(routes=_pmd_routes({"1": day2[1:]}))
    assert client.update_csv(csv, "daily_averages", tidy=tidy).empty
    assert csv.read_bytes() == before


def test_update_csv_stations_logs_price_changes(tmp_path: Path) -> None:
    """Station prices form a log: a new updated_at appends, ids round-trip."""
    csv = tmp_path / "prices.csv"
    client, _ = _client()
    assert len(client.update_csv(csv, "stations")) == 3
    assert client.update_csv(csv, "stations").empty

    routes = _default_routes()
    moved = [dict(r) for r in _STATION_ROWS]
    moved[1] |= {"Preco": "1,879 €", "DataAtualizacao": "2026-10-27 08:00"}
    routes["PesquisarPostos"] = lambda _p: _FakeResponse(200, _ok(moved))
    client, _ = _client(routes=routes)
    changed = client.update_csv(csv, "stations")
    assert changed["price"].tolist() == pytest.approx([1.879])
    stored = pd.read_csv(csv)
    assert len(stored) == 4
    assert stored[stored["station_id"] == 10002]["price"].tolist() == pytest.approx(
        [1.869, 1.879]
    )


def test_new_observations_frame_path_and_revisions(tmp_path: Path) -> None:
    """new_observations works on frames and paths; revisions are optional."""
    routes = _pmd_routes({"1": [_pmd_row("2026-10-23", "Gasóleo simples", "1,975")]})
    client, _ = _client(routes=routes)
    have = client.daily_averages()
    assert client.new_observations(have).empty
    assert len(client.new_observations(tmp_path / "none.csv")) == 1
    altered = have.copy()
    altered.loc[0, "mean_price"] = 9.0
    assert len(client.new_observations(altered)) == 1
    assert client.new_observations(altered, include_revisions=False).empty
    csv = tmp_path / "have.csv"
    have.to_csv(csv, index=False)
    assert client.new_observations(str(csv)).empty


def test_update_csv_rejects_catalogues(tmp_path: Path) -> None:
    """A catalogue has no time key to upsert on."""
    client, _ = _client()
    with pytest.raises(ValueError, match="time key"):
        client.update_csv(tmp_path / "f.csv", "fuel_types")


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_refuses_the_other_shape(tmp_path: Path, tidy: bool) -> None:
    """A CSV in the other shape (tidy or not) raises and is left untouched."""
    csv = tmp_path / "pmd.csv"
    day = [_pmd_row("2026-10-23", "Gasóleo simples", "1,975")]
    client, _ = _client(routes=_pmd_routes({"1": day}))
    client.update_csv(csv, "daily_averages", tidy=tidy)
    before = csv.read_bytes()
    stored = "tidy" if tidy else "default"
    with pytest.raises(ValueError, match=f"holds a {stored} extract"):
        client.update_csv(csv, "daily_averages", tidy=not tidy)
    with pytest.raises(ValueError, match=f"holds a {stored} extract"):
        client.new_observations(pd.read_csv(csv), tidy=not tidy)
    assert csv.read_bytes() == before


def test_cli_update_csv_station_prices(cli: core._Cli) -> None:
    """update-csv keeps one station's board, given --station-id."""
    command = ["update-csv", "b.csv", "--dataset", "station-prices"]
    status = fire.Fire(cli, command=[*command, "--station-id", "10001"])
    assert status.startswith("Wrote 3 new/revised rows")
    status = fire.Fire(cli, command=[*command, "--station-id", "10001"])
    assert status.startswith("Wrote 0 new/revised rows")
    with pytest.raises(ValueError, match="needs --station-id"):
        fire.Fire(cli, command=command)


def test_cli_tidy_parquet_and_update_csv(cli: core._Cli, tmp_path: Path) -> None:
    """--tidy, --out .parquet and update-csv through Fire."""
    table = fire.Fire(cli, command=["stations", "--tidy"])
    assert table.splitlines()[0].split() == [
        "date",
        "station_id",
        "fuel",
        "value",
        "unit",
    ]
    out = fire.Fire(
        cli,
        command=["daily-averages", "--start", "2026-10-19", "--end", "2026-10-26",
                 "--tidy", "--out", "pmd.parquet"],
    )  # fmt: skip
    assert out == f"Wrote {Path('outputs') / 'pmd.parquet'}"
    assert "variable" in pd.read_parquet(tmp_path / "outputs" / "pmd.parquet").columns
    board = fire.Fire(cli, command=["station", "10001", "--tidy", "--out", "b.csv"])
    assert board == f"Wrote {Path('outputs') / 'b.csv'}"

    status = fire.Fire(
        cli,
        command=["update-csv", "u.csv", "--start", "2026-10-19", "--end",
                 "2026-10-26"],
    )  # fmt: skip
    assert status == f"Wrote 4 new/revised rows -> {Path('outputs') / 'u.csv'}"
    status = fire.Fire(
        cli, command=["update-csv", "s.csv", "--dataset", "stations", "--tidy"]
    )
    assert status.startswith("Wrote 3 new/revised rows")
