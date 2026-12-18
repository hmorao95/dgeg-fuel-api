"""
This module holds synthetic DGEG answers and a fake ``requests.Session`` for the tests.

:class:`FakeSession` stands in for ``requests.Session`` and answers each
endpoint with synthetic payloads shaped like the DGEG API's answers (made-up
stations, brands and prices; see ``NOTICE.md``). :func:`make_client` builds a
:class:`~dgeg_fuel.DGEGFuel` wired to it, without the throttle.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For the JSON text of a fake body
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For loose JSON types
    cast,  # For typing the fake session as a real one
)

import pandas as pd  # For checking string dtypes
from openpyxl import load_workbook  # For opening the written workbook
from wrapkit.http import Throttle  # For a client without a throttle

from dgeg_fuel import (
    DGEGFuel,  # For the client the fakes build
)
from dgeg_fuel import client as dgeg_client  # For the client module's base URL

if TYPE_CHECKING:
    from collections.abc import Callable  # For the type of the route handlers
    from pathlib import Path  # For the type of the workbook path

    import requests  # For the type of the session in casts


# --------------------------------------------------------------------------- #
# Canned payloads: synthetic
# --------------------------------------------------------------------------- #
# _SYNTHETIC: these payloads copy the shape of the API's answers (field names,
# the success envelope, Portuguese price text such as "1,859 €", timestamps)
# but every station, brand, address, coordinate, logo file, count and price is
# made up. The ids of fuels, brands, districts and municipalities are kept as
# keys, with the API's fuel, station-type, district and municipality labels.


def ok(result: object) -> dict[str, Any]:
    """This function wraps a payload in the API's success envelope."""
    return {"status": True, "mensagem": "sucesso", "resultado": result, "token": None}


NONE_FOUND = {
    "status": False,
    "mensagem": "Nenhum preço encontrado.",
    "resultado": None,
    "token": None,
}

FUELS = [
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
BRANDS = [
    {"Descritivo": "MARCA A", "Id": 5},
    {"Descritivo": "MARCA B", "Id": 11},
    {"Descritivo": "MARCA C", "Id": 29},
    {"Descritivo": "MARCA D", "Id": 56},
]
STATION_TYPES = [
    {"Descritivo": "Área comercial (Hipermercados)", "Id": 2},
    {"Descritivo": "Auto-estrada", "Id": 1},
    {"Descritivo": "Outro", "Id": 3},
]
DISTRICTS = [
    {"Descritivo": "Aveiro", "Id": 1},
    {"Descritivo": "Lisboa", "Id": 11},
    {"Descritivo": "Porto", "Id": 13},
]
MUNICIPALITIES = [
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

STATION_ROWS = [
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

STATION_DETAIL = {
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
UNKNOWN_STATION = dict.fromkeys(STATION_DETAIL, None) | {"Observacoes": "-"}


def pmd_row(day: str, fuel: str, mean: str) -> dict[str, Any]:
    """This function returns one PMD row shaped like the API's."""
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
PMD_PAGES = {
    "1": [
        pmd_row("2026-10-23", "Gasóleo simples", "1,975"),
        pmd_row("2026-10-23", "Gasolina simples 95", "1,894"),
        pmd_row("2026-10-24", "Gasóleo simples", "1,974"),
        pmd_row("2026-10-24", "Gasolina simples 95", "1,892"),
    ],
    "2": [
        pmd_row("2026-10-25", "Gasóleo simples", "1,974"),
        pmd_row("2026-10-25", "Gasolina simples 95", "1,891"),
    ],
}

# --------------------------------------------------------------------------- #
# A fake requests.Session
# --------------------------------------------------------------------------- #


class FakeResponse:
    """This class mimics the parts of ``requests.Response`` the client reads."""

    def __init__(
        self,
        status_code: int,
        body: object,
        content_type: str = "application/json; charset=utf-8",
        headers: dict[str, str] | None = None,
    ) -> None:
        """This method stores the status, the body (JSON-able or raw text), its type and headers."""
        self.status_code = status_code
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.headers = {"Content-Type": content_type, **(headers or {})}
        self.reason = "Bad Request" if status_code >= 400 else "OK"

    def json(self) -> Any:  # ruff: ignore[any-type] - mirrors requests.Response.json
        """This method decodes the body, raising ``ValueError`` like requests does."""
        return json.loads(self.text)


def default_routes() -> dict[str, Callable[[dict[str, str]], FakeResponse]]:
    """This function answers every endpoint the way the real API did."""

    def stations(params: dict[str, str]) -> FakeResponse:
        # Two rows per page; filter on fuel ids like the API does.
        rows = STATION_ROWS
        if params.get("idsTiposComb") == "2101":
            rows = [
                r | {"Quantidade": 1}
                for r in rows
                if r["Combustivel"] == "Gasóleo simples"
            ]
        if params.get("idMarca") == "99":
            return FakeResponse(
                200, {**NONE_FOUND, "mensagem": "Nenhum posto encontrado."}
            )
        size = int(params["qtdPorPagina"])
        start = (int(params["pagina"]) - 1) * size
        page = rows[start : start + size]
        return FakeResponse(
            200,
            ok(page)
            if page
            else {**NONE_FOUND, "mensagem": "Nenhum posto encontrado."},
        )

    def detail(params: dict[str, str]) -> FakeResponse:
        if params["id"] == "10001":
            return FakeResponse(200, ok(STATION_DETAIL))
        return FakeResponse(200, ok(UNKNOWN_STATION))

    def municipalities(params: dict[str, str]) -> FakeResponse:
        wanted = params.get("idDistrito")
        rows = [
            m for m in MUNICIPALITIES if not wanted or str(m["IdDistrito"]) == wanted
        ]
        return FakeResponse(200, ok(rows))

    def pmd(params: dict[str, str]) -> FakeResponse:
        rows = PMD_PAGES.get(params["pagina"])
        return FakeResponse(200, ok(rows) if rows else NONE_FOUND)

    return {
        "GetTiposCombustiveis": lambda _p: FakeResponse(200, ok(FUELS)),
        "GetMarcas": lambda _p: FakeResponse(200, ok(BRANDS)),
        "GetTiposPostos": lambda _p: FakeResponse(200, ok(STATION_TYPES)),
        "GetDistritos": lambda _p: FakeResponse(200, ok(DISTRICTS)),
        "GetMunicipios": municipalities,
        "PesquisarPostos": stations,
        "GetDadosPosto": detail,
        "PMD": pmd,
    }


class FakeSession:
    """This class serves canned responses by endpoint and records every request."""

    def __init__(
        self, routes: dict[str, Callable[[dict[str, str]], FakeResponse]] | None = None
    ) -> None:
        """This method keeps the routing table: endpoint name -> handler of the query."""
        self.routes = routes or default_routes()
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, params: dict[str, str], **_kwargs: Any) -> FakeResponse:
        """This method dispatches on the endpoint name; unknown paths get the HTML redirect."""
        endpoint = url.removeprefix(dgeg_client._BASE_URL)
        self.calls.append((endpoint, params))
        handler = self.routes.get(endpoint)
        if handler is None:
            return FakeResponse(301, "<html>Moved</html>", "text/html")
        return handler(params)


def make_client(
    routes: dict[str, Callable[[dict[str, str]], FakeResponse]] | None = None,
) -> tuple[DGEGFuel, FakeSession]:
    """This function builds a client wired to a fake session (no throttle)."""
    session = FakeSession(routes)
    client = DGEGFuel(
        backoff=0.0,
        session=cast("requests.Session", session),
    )
    # Tests of other behaviour do not sleep; the throttle tests use a real one.
    client.throttle = Throttle()
    return client, session


def endpoints(session: FakeSession) -> list[str]:
    """This function returns the endpoints a fake session was asked for, in order."""
    return [endpoint for endpoint, _ in session.calls]


def string_dtyped(frame: pd.DataFrame, columns: list[str]) -> bool:
    """This function returns whether every named column has the pandas string dtype."""
    return all(isinstance(frame[c].dtype, pd.StringDtype) for c in columns)


def pmd_routes(pages: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """This function returns routes whose PMD endpoint serves ``pages``."""
    routes = default_routes()
    routes["PMD"] = lambda p: FakeResponse(
        200, ok(pages[p["pagina"]]) if p["pagina"] in pages else NONE_FOUND
    )
    return routes


# Formula-like text from the API, which Excel output must keep as text.
FORMULA = '=HYPERLINK("http://x","y")'


def formula_frame(**_kwargs: Any) -> pd.DataFrame:
    """This function stands in for a dataset: formula-like text in a value and a header."""
    return pd.DataFrame({"=1+1": [FORMULA], "value": [1.5]})


def assert_formulas_are_text(path: Path) -> None:
    """This function checks the workbook stores the formula-like text as text, not formulas."""
    sheet = load_workbook(path)["Sheet1"]
    header, cell = sheet["A1"], sheet["A2"]
    assert (header.value, header.data_type) == ("=1+1", "s")
    assert (cell.value, cell.data_type) == (FORMULA, "s")
    assert sheet["B1"].value == "value"
    assert sheet.max_column == 2
