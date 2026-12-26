"""This module tests :mod:`dgeg_fuel.client`; the network is faked throughout."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For date bounds
import errno  # For the error of a refused folder
import logging  # For the log levels caplog captures
import os  # For the null device and the operating system
import stat  # For the mode of a file
import subprocess  # For asking Windows who may open a file  # ruff: ignore[suspicious-subprocess-import] - runs icacls
import time  # For patching out sleeps
from pathlib import Path  # For the output paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    cast,  # For typing the fakes as real objects
)

import numpy as np  # For ids held in NumPy arrays
import pandas as pd  # For timestamps and dtype checks
import pytest  # For fixtures, parameters, patches and raised errors
import requests  # For the session type in casts
import wrapkit.testing as wrapkit_testing  # For wrapkit's recording session
from openpyxl.utils.exceptions import (
    IllegalCharacterError,  # For text a workbook cannot hold
)
from wrapkit.http import Throttle  # For a fresh throttle

from dgeg_fuel import (
    RATE_LIMIT,  # For the request rate limit
    DGEGError,  # For the package error
    DGEGFuel,  # For the client under test
    RateLimitError,  # For the rate-limit error
    Station,  # For the station record
    frames,  # For the Excel row limit
    parsing,  # For the PMD price columns
)
from dgeg_fuel import client as dgeg_client  # For the client module's page sizes
from fakes import (
    DISTRICTS,  # For the synthetic districts
    NONE_FOUND,  # For the "Nenhum" answer
    FakeResponse,  # For a fake answer
    FakeSession,  # For a fake session
    assert_formulas_are_text,  # For checking formula-like text
    default_routes,  # For the fake API's routes
    endpoints,  # For the endpoints a session was asked for
    formula_frame,  # For a frame with formula-like text
    make_client,  # For a client on the fake session
    ok,  # For the success envelope
    pmd_routes,  # For routes that serve given PMD pages
    pmd_row,  # For one PMD row
)

if TYPE_CHECKING:
    from collections.abc import Callable  # For the type of the route handlers


# --------------------------------------------------------------------------- #
# The _request choke point
# --------------------------------------------------------------------------- #


def test_default_session_sends_honest_user_agent() -> None:
    """This function checks that a client-built session names this package and its home page."""
    client = DGEGFuel()
    agent = str(client.session.headers["User-Agent"])
    assert agent.startswith("dgeg-fuel-api/")
    assert agent.endswith("(+https://github.com/hmorao95/dgeg-fuel-api)")
    assert "Mozilla" not in agent
    assert client.session.headers["Accept"] == "application/json"
    assert not hasattr(client, "cache_dir")


def test_request_unwraps_envelope_and_no_result() -> None:
    """This function checks that ``resultado`` comes back; "Nenhum ..." becomes ``None``."""
    client, _ = make_client()
    assert client._request("GetDistritos") == DISTRICTS
    assert client._request("PMD", {"pagina": 99}) is None


def test_request_raises_on_status_false() -> None:
    """This function checks that a false status with any other message raises DGEGError."""
    routes: dict[str, Callable[[dict[str, str]], FakeResponse]] = {
        "X": lambda _p: FakeResponse(
            200, {"status": False, "mensagem": "Erro interno", "resultado": None}
        )
    }
    client, _ = make_client(routes=routes)
    with pytest.raises(DGEGError, match="Erro interno"):
        client._request("X")


def test_request_raises_on_html_redirect() -> None:
    """This function checks that unknown paths answer with an HTML 301, reported as non-JSON."""
    client, _ = make_client()
    with pytest.raises(DGEGError, match="non-JSON answer for Nope"):
        client._request("Nope")


def test_request_raises_on_http_error_with_message() -> None:
    """This function checks that an HTTP 400 carries the API's ``Message`` into the error."""
    routes: dict[str, Callable[[dict[str, str]], FakeResponse]] = {
        "GetDadosPosto": lambda _p: FakeResponse(
            400, {"Message": "The request is invalid."}
        )
    }
    client, _ = make_client(routes=routes)
    with pytest.raises(DGEGError, match=r"HTTP 400\): The request is invalid"):
        client._request("GetDadosPosto", {"id": "abc"})


def test_request_raises_on_json_without_envelope() -> None:
    """This function checks that JSON lacking ``status`` is not a valid answer."""
    routes: dict[str, Callable[[dict[str, str]], FakeResponse]] = {
        "X": lambda _p: FakeResponse(200, {"Message": "odd"})
    }
    client, _ = make_client(routes=routes)
    with pytest.raises(DGEGError, match="odd"):
        client._request("X")


def test_request_retries_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that 5xx answers are retried with doubling waits, then succeed."""
    answers = [
        FakeResponse(503, "busy", "text/plain"),
        FakeResponse(502, "busy", "text/plain"),
        FakeResponse(200, ok([])),
    ]
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    client, session = make_client(routes={"X": lambda _p: answers.pop(0)})
    client.backoff = 0.5
    assert client._request("X") == []
    assert len(session.calls) == 3
    assert sleeps == [0.5, 1.0]


def test_request_gives_up_after_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a persistent 5xx surfaces as DGEGError once retries run out."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    client, session = make_client(
        routes={"X": lambda _p: FakeResponse(500, "boom", "text/plain")}
    )
    with pytest.raises(DGEGError, match="HTTP 500"):
        client._request("X")
    assert len(session.calls) == client.max_retries + 1


def test_every_request_goes_to_the_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that nothing is cached: a repeat request is sent again and nothing is written."""
    monkeypatch.chdir(tmp_path)
    client, session = make_client()
    client._request("GetDistritos")
    client._request("GetDistritos")
    assert len(session.calls) == 2
    assert list(tmp_path.iterdir()) == []


def test_request_after_an_error_reply_asks_again() -> None:
    """This function checks that after an API error reply, the next call asks the API again."""
    replies = [
        FakeResponse(
            200, {"status": False, "mensagem": "Erro interno", "resultado": None}
        ),
        FakeResponse(200, ok(DISTRICTS)),
    ]
    client, session = make_client({"GetDistritos": lambda _p: replies.pop(0)})
    with pytest.raises(DGEGError, match="Erro interno"):
        client._request("GetDistritos")
    assert client._request("GetDistritos") == DISTRICTS
    assert len(session.calls) == 2


def test_nothing_found_is_none_and_asked_again() -> None:
    """This function checks that a "Nenhum ..." reply means None, and a repeat asks the API again."""
    empty = {"status": False, "mensagem": "Nenhum posto encontrado", "resultado": None}
    client, session = make_client(
        {"PesquisarPostos": lambda _p: FakeResponse(200, empty)}
    )
    assert client._request("PesquisarPostos") is None
    assert client._request("PesquisarPostos") is None
    assert len(session.calls) == 2


def test_rate_limit_is_one_request_per_second() -> None:
    """This function checks that the enforced limit is one request per second, with its source."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source


@pytest.mark.parametrize("rps", [None, 0])
def test_default_rate_is_the_limit_and_cannot_be_disabled(rps: float | None) -> None:
    """This function checks that ``None`` and ``0`` mean the limit's rate, not "no throttle"."""
    client = DGEGFuel(requests_per_second=rps)
    assert client.throttle.interval == RATE_LIMIT.interval
    assert client.throttle.limit is RATE_LIMIT


def test_slower_rate_is_allowed() -> None:
    """This function checks that a caller may space requests further apart."""
    assert DGEGFuel(requests_per_second=0.5).throttle.interval == pytest.approx(2.0)


def test_faster_rate_raises() -> None:
    """This function checks that asking for more than the limit fails at construction."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        DGEGFuel(requests_per_second=2.0)


def test_clients_share_one_budget() -> None:
    """This function checks that two clients draw on the same request history (one key per host)."""
    first, second = DGEGFuel(), DGEGFuel()
    assert first.throttle._state is second.throttle._state


def test_throttle_waits_between_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that the client sleeps out the rest of the one-second interval."""
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    client = DGEGFuel(session=cast("requests.Session", FakeSession()))
    monkeypatch.setattr(client.throttle._state, "last", 99.75)
    client._request("GetDistritos")
    assert sleeps == [0.75]


def _counting_throttle(client: DGEGFuel, monkeypatch: pytest.MonkeyPatch) -> list[None]:
    """This function replaces the client's throttle wait with a counter; it returns the tally."""
    waits: list[None] = []
    monkeypatch.setattr(client.throttle, "wait", lambda: waits.append(None))
    return waits


def test_every_request_waits_on_the_throttle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that catalogues, paged searches and paged averages each wait once per GET."""
    monkeypatch.setattr(dgeg_client, "_STATION_PAGE", 2)
    monkeypatch.setattr(dgeg_client, "_PMD_PAGE", 2)
    client, session = make_client()
    client.throttle = DGEGFuel().throttle
    waits = _counting_throttle(client, monkeypatch)
    client.fuel_types()
    client.stations(fuels=3201)
    client.daily_averages([3201], start="2026-10-20", end="2026-10-24")
    assert len(session.calls) > 3
    assert len(waits) == len(session.calls)


def test_retries_wait_on_the_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that every retry attempt waits its turn too."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    answers = [
        FakeResponse(429, "slow down", "text/plain"),
        FakeResponse(503, "busy", "text/plain"),
        FakeResponse(200, ok([])),
    ]
    client, session = make_client(routes={"X": lambda _p: answers.pop(0)})
    client.throttle = DGEGFuel().throttle
    waits = _counting_throttle(client, monkeypatch)
    assert client._request("X") == []
    assert len(session.calls) == len(waits) == 3


def test_retry_after_is_honoured(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a 429 with ``Retry-After`` waits as long as the server asks."""
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    answers = [
        FakeResponse(429, "slow down", "text/plain", {"Retry-After": "45"}),
        FakeResponse(200, ok([])),
    ]
    client, _ = make_client(routes={"X": lambda _p: answers.pop(0)})
    assert client._request("X") == []
    assert sleeps == [45.0]


def test_long_retry_after_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a ``Retry-After`` beyond 120 s ends the retries with a clear error."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    client, session = make_client(
        routes={
            "X": lambda _p: FakeResponse(
                429, "slow down", "text/plain", {"Retry-After": "3600"}
            )
        }
    )
    with pytest.raises(DGEGError, match=r"HTTP 429.*retry after 3600s"):
        client._request("X")
    assert len(session.calls) == 1


def test_dropped_connection_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a connection error is retried like a 5xx."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    calls: list[int] = []

    def flaky(_p: dict[str, str]) -> FakeResponse:
        calls.append(1)
        if len(calls) == 1:
            raise requests.ConnectionError
        return FakeResponse(200, ok([]))

    client, _ = make_client(routes={"X": flaky})
    assert client._request("X") == []
    assert len(calls) == 2


def _wrapkit_client(
    *answers: requests.Response | BaseException,
) -> tuple[DGEGFuel, wrapkit_testing.FakeSession]:
    """This function builds a client on wrapkit's recording session, without the throttle."""
    session = wrapkit_testing.FakeSession(*answers)
    client = DGEGFuel(backoff=0.0, session=session)
    client.throttle = Throttle()
    return client, session


def test_requests_do_not_follow_redirects() -> None:
    """This function checks that every GET is sent with ``allow_redirects=False`` and the timeout."""
    client, session = _wrapkit_client(wrapkit_testing.FakeResponse(json=ok(DISTRICTS)))
    assert client._request("GetDistritos") == DISTRICTS
    method, url, kwargs = session.calls[0]
    assert (method, url) == ("GET", f"{dgeg_client._BASE_URL}GetDistritos")
    assert kwargs["allow_redirects"] is False
    assert kwargs["timeout"] == pytest.approx(30.0)


def test_a_callers_session_keeps_its_user_agent() -> None:
    """This function checks that a caller's session with its own User-Agent is left alone."""
    client, session = _wrapkit_client(wrapkit_testing.FakeResponse(json=ok([])))
    session.headers["User-Agent"] = "caller-agent/1.0"
    client._request("GetDistritos")
    sent = session.calls[0][2].get("headers") or {}
    assert "User-Agent" not in sent
    assert session.headers["User-Agent"] == "caller-agent/1.0"
    assert session.headers["Accept"] == "*/*"


def test_a_callers_session_with_the_default_agent_names_the_client() -> None:
    """This function checks that a session still on requests' own User-Agent sends the client's instead."""
    client, session = _wrapkit_client(wrapkit_testing.FakeResponse(json=ok([])))
    client._request("GetDistritos")
    assert session.calls[0][2]["headers"] == {"User-Agent": client.user_agent}
    assert client.user_agent.startswith("dgeg-fuel-api/")


def test_client_built_session_is_closed_and_a_callers_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that ``close`` (or ``with``) closes only a session the client created."""
    closed: list[bool] = []
    with DGEGFuel() as own:
        monkeypatch.setattr(own.session, "close", lambda: closed.append(True))
    assert closed == [True]
    session = wrapkit_testing.FakeSession()
    DGEGFuel(session=session).close()
    assert not session.closed


def test_request_line_leaves_out_empty_filters(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that the DEBUG request line names the endpoint and the filters that are set."""
    client, _ = make_client()
    with caplog.at_level(logging.DEBUG, logger="dgeg_fuel"):
        client._request("GetMunicipios", {"idDistrito": 11, "idMarca": None})
    assert "GET GetMunicipios idDistrito=11" in [r.getMessage() for r in caplog.records]


def test_retry_is_logged_at_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a retried request is one WARNING line naming the endpoint."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    answers = [FakeResponse(503, "busy", "text/plain"), FakeResponse(200, ok([]))]
    client, _ = make_client(routes={"X": lambda _p: answers.pop(0)})
    client.backoff = 2.0
    with caplog.at_level(logging.WARNING, logger="dgeg_fuel"):
        client._request("X")
    assert [r.getMessage() for r in caplog.records] == [
        "Retrying GET X in 2.0s (attempt 2/4): HTTP 503"
    ]


def test_max_retries_can_change_after_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that ``max_retries`` is read on every request, like ``backoff``."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    client, session = make_client(
        routes={"X": lambda _p: FakeResponse(500, "boom", "text/plain")}
    )
    client.max_retries = 1
    with pytest.raises(DGEGError, match="HTTP 500"):
        client._request("X")
    assert len(session.calls) == 2


def test_repr_shows_the_settings() -> None:
    """This function checks that ``repr`` shows the timeout and the retry settings."""
    assert repr(DGEGFuel(timeout=10.0, max_retries=2, backoff=0.5)) == (
        "DGEGFuel(timeout=10.0, max_retries=2, backoff=0.5)"
    )


# --------------------------------------------------------------------------- #
# Catalogues and name resolution
# --------------------------------------------------------------------------- #


def test_fuel_types() -> None:
    """This function checks that fuel types come back sorted by id with English columns and booleans."""
    client, _ = make_client()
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
    """This function checks that brands, station types and districts are read once per client."""
    client, session = make_client()
    assert client.brands()["name"].tolist() == [
        "MARCA A",
        "MARCA B",
        "MARCA C",
        "MARCA D",
    ]
    assert client.station_types()["id"].tolist() == [1, 2, 3]
    assert client.districts().loc[1, "name"] == "Lisboa"
    client.districts()
    assert endpoints(session).count("GetDistritos") == 1


def test_municipalities_all_and_by_district_name() -> None:
    """This function checks all municipalities, or one district's, resolved from its name."""
    client, session = make_client()
    everything = client.municipalities()
    assert len(everything) == 3
    assert list(everything.columns) == ["id", "name", "district_id", "district"]
    lisboa = client.municipalities("lisboa")
    assert set(lisboa["name"]) == {"Lisboa", "Oeiras"}
    assert session.calls[-1] == ("GetMunicipios", {"idDistrito": "11"})


def test_resolve_names_and_ids() -> None:
    """This function checks that ids pass through; names match case- and accent-insensitively."""
    client, session = make_client()
    assert client._resolve([3201, "2101", "GASOLEO SIMPLES"], "fuel") == [3201, 2101]
    assert client._resolve(None, "fuel") == []
    assert client._resolve_one("marca c", "brand") == 29
    assert client._resolve_one(None, "brand") is None
    assert client._resolve_one("Auto-estrada", "station type") == 1
    assert endpoints(session).count("GetTiposCombustiveis") == 1


def test_resolve_unknown_name_raises() -> None:
    """This function checks that an unknown name raises a ValueError listing known names."""
    client, _ = make_client()
    with pytest.raises(
        ValueError,
        match=r"Unknown fuel 'Hidrogénio'\. Known names include: .*Gasóleo simples",
    ):
        client._resolve("Hidrogénio", "fuel")


@pytest.mark.parametrize(
    "ids",
    [
        pd.Series([3201, 2101]),
        pd.Index([3201, 2101]),
        np.array([3201, 2101]),
        [np.int64(3201), np.int64(2101)],
        dict.fromkeys([3201, 2101]).keys(),
        pd.Series(["Gasolina simples 95", "Gasóleo simples"]),
    ],
    ids=["Series", "Index", "array", "numpy integers", "dict keys", "names"],
)
def test_resolve_takes_any_collection(ids: object) -> None:
    """This function checks that pandas, NumPy and other collections count as a list of ids or names."""
    client, _ = make_client()
    assert client._resolve(ids, "fuel") == [3201, 2101]
    assert client._resolve((i for i in [ids]), "fuel") == [3201, 2101]


@pytest.mark.parametrize(
    "nothing",
    [[], (), set(), "", " ", ",", pd.Series(dtype="int64"), np.array([]), iter(())],
    ids=[
        "list",
        "tuple",
        "set",
        "text",
        "blank",
        "comma",
        "Series",
        "array",
        "iterator",
    ],
)
def test_empty_selection_is_an_error(nothing: object) -> None:
    """This function checks that an empty selection does not mean everything, and that no data are asked for."""
    client, session = make_client()
    with pytest.raises(ValueError, match="selects nothing"):
        client.daily_averages(fuels=nothing)
    with pytest.raises(ValueError, match="selects nothing"):
        client.stations(municipalities=nothing)
    assert session.calls == []


def test_empty_filter_of_one_value_is_an_error(tmp_path: Path) -> None:
    """This function checks that a blank brand or district is refused too, and None still means no filter."""
    client, session = make_client()
    with pytest.raises(ValueError, match="empty brand"):
        client.to_csv(tmp_path / "s.csv", "stations", brand="")
    with pytest.raises(ValueError, match="empty district"):
        client.municipalities("")
    assert session.calls == []
    assert len(client.stations(brand=None, municipalities=None)) == 3


def test_option_without_a_value_is_an_error() -> None:
    """This function checks that True, which the command line passes for a bare --fuels, is not taken for id 1."""
    client, session = make_client()
    with pytest.raises(ValueError, match="got True"):
        client.daily_averages(fuels=True)
    with pytest.raises(ValueError, match="got True"):
        client.stations(municipalities=True)
    assert session.calls == []


def test_resolve_one_rejects_several() -> None:
    """This function checks that single-valued filters reject more than one id."""
    client, _ = make_client()
    with pytest.raises(ValueError, match="Expected one district"):
        client._resolve_one("1,11", "district")


# --------------------------------------------------------------------------- #
# Stations
# --------------------------------------------------------------------------- #


def test_stations_pages_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that every page is fetched; prices, units and times are parsed."""
    monkeypatch.setattr(dgeg_client, "_STATION_PAGE", 2)
    client, session = make_client()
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
    """This function checks that a short page ends the loop without asking for another."""
    client, session = make_client()
    frame = client.stations(fuels="Gasóleo simples")
    assert frame["fuel"].unique().tolist() == ["Gasóleo simples"]
    assert endpoints(session).count("PesquisarPostos") == 1


def test_stations_municipality_names_without_district() -> None:
    """This function checks that without a district, municipality names resolve nationally."""
    client, session = make_client()
    client.stations(municipalities=["Oeiras", "Porto"])
    query = next(p for e, p in session.calls if e == "PesquisarPostos")
    assert query["idsMunicipios"] == "161,182"


def test_stations_none_found_is_empty() -> None:
    """This function checks that no station found yields an empty frame with the usual columns."""
    client, _ = make_client()
    frame = client.stations(brand=99)
    assert frame.empty
    assert "price_unit" in frame.columns


# --------------------------------------------------------------------------- #
# One station
# --------------------------------------------------------------------------- #


def test_station_details() -> None:
    """This function checks that GetDadosPosto becomes a Station with parsed prices."""
    client, _ = make_client()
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
    """This function checks that an all-null answer means the id does not exist."""
    client, _ = make_client()
    with pytest.raises(ValueError, match="No station with id 1"):
        client.station(1)


def test_station_prices_frame() -> None:
    """This function checks that the price board comes back as a tidy frame."""
    client, _ = make_client()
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
    """This function checks that pages hold N dates; paging stops at a page with fewer."""
    monkeypatch.setattr(dgeg_client, "_PMD_PAGE", 2)
    client, session = make_client()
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
    for col in parsing._PMD_PRICES:
        assert frame[col].dtype == "float64"


def test_daily_averages_stops_on_no_result(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that a full last page is followed by a "Nenhum" page, which ends the loop."""
    monkeypatch.setattr(dgeg_client, "_PMD_PAGE", 1)
    routes = default_routes()
    pages = {"1": [pmd_row("2026-10-25", "Gasóleo simples", "1,974")]}
    routes["PMD"] = lambda p: FakeResponse(
        200, ok(pages[p["pagina"]]) if p["pagina"] in pages else NONE_FOUND
    )
    client, session = make_client(routes=routes)
    frame = client.daily_averages(2101, start="2026-10-25", end="2026-10-25")
    assert len(frame) == 1
    assert endpoints(session).count("PMD") == 2


def test_daily_averages_defaults_and_empty() -> None:
    """This function checks that default range is the last 30 days; no rows gives an empty frame."""
    routes = default_routes()
    routes["PMD"] = lambda _p: FakeResponse(200, NONE_FOUND)
    client, session = make_client(routes=routes)
    frame = client.daily_averages()
    assert frame.empty
    assert "mean_price" in frame.columns
    query = session.calls[-1][1]
    span = dt.date.fromisoformat(query["dataFim"]) - dt.date.fromisoformat(
        query["dataIni"]
    )
    assert span.days == 30
    assert not query["idsTiposComb"]


def test_daily_averages_unpublished_figures_are_missing() -> None:
    """This function checks that a price of zero is missing, and that a real zero deviation is kept."""
    fuel = "Gasóleo simples"
    zero = "0,000 €"
    no_mean = pmd_row("2015-09-04", fuel, "0,000") | {"PrecoMedioC4": "0,0000 €"}
    no_range = pmd_row("2015-09-05", fuel, "1,100") | dict.fromkeys(
        ("PrecoMedioSDesc", "DescPadrao", "PrecoMin", "PrecoMax"), zero
    )
    one_price = pmd_row("2015-09-06", fuel, "1,100") | {
        "DescPadrao": zero,
        "PrecoMin": "1,100 €",
        "PrecoMax": "1,100 €",
    }
    client, _ = make_client(routes=pmd_routes({"1": [no_mean, no_range, one_price]}))
    frame = client.daily_averages()
    missing = [
        [c for c in frame.columns if frame[c].isna().iloc[day]] for day in range(3)
    ]
    assert missing == [
        ["mean_price", "mean_price_4dp"],
        ["mean_price_before_discount", "price_std", "min_price", "max_price"],
        [],
    ]
    assert frame["price_std"].iloc[2] == 0
    assert (frame["num_stations"] == 1500).all()
    tidy = client.daily_averages(tidy=True)
    assert tidy["value"].isna().sum() == 6
    assert tidy.loc[tidy["value"] == 0, "variable"].tolist() == ["price_std"]


def test_daily_averages_rejects_reversed_range() -> None:
    """This function checks that a start after the end is a user error."""
    client, _ = make_client()
    with pytest.raises(ValueError, match="after end"):
        client.daily_averages(start="2026-10-26", end="2026-10-01")


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #


def test_writers(tmp_path: Path) -> None:
    """This function checks that each writer fetches the named dataset and writes the file."""
    client, _ = make_client()
    csv = client.to_csv(tmp_path / "s.csv", "stations", fuels=3201)
    assert pd.read_csv(csv)["price"].tolist() == pytest.approx([1.859, 1.869, 2.049])
    client.to_excel(tmp_path / "d.xlsx", "districts")
    client.to_parquet(
        tmp_path / "p.parquet", "daily-averages", start="2026-10-19", end="2026-10-26"
    )
    assert len(pd.read_parquet(tmp_path / "p.parquet")) == 4
    client.to_json(tmp_path / "f.json", "fuel_types")
    assert "Gasóleo simples" in (tmp_path / "f.json").read_text("utf-8")


def test_to_excel_writes_formulas_as_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that to_excel stores text starting with ``=``, header included, as text."""
    client, _ = make_client()
    monkeypatch.setattr(client, "districts", formula_frame)
    assert_formulas_are_text(client.to_excel(tmp_path / "f.xlsx", "districts"))


@pytest.mark.parametrize("kind", ["csv", "parquet", "json"])
def test_failed_write_keeps_the_earlier_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """This function checks that a write that stops halfway leaves the earlier file as it was, and nothing else."""
    client, _ = make_client()
    writers = {
        "csv": (client.to_csv, "to_csv"),
        "parquet": (client.to_parquet, "to_parquet"),
        "json": (client.to_json, "to_json"),
    }
    write, method = writers[kind]
    path = write(tmp_path / f"d.{kind}", "districts")
    before = path.read_bytes()

    def full_disk(_frame: pd.DataFrame, target: Path, **_kwargs: object) -> None:
        target.write_bytes(b"half")
        msg = "No space left on device"
        raise OSError(msg)

    monkeypatch.setattr(pd.DataFrame, method, full_disk)
    with pytest.raises(OSError, match="No space left"):
        write(path, "districts")
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name != "nt", reason="icacls is a Windows program")
def test_export_has_the_access_rights_of_its_folder(tmp_path: Path) -> None:
    """This function checks that on Windows whoever may open a file written directly in a folder may open an export there."""
    # pytest's own folder is private, so the group Users is let into one inside it.
    folder = tmp_path / "shared"
    folder.mkdir()

    def icacls(name: str, *change: str) -> list[bytes]:
        """This function returns the rights that Windows lists for a file, without its name."""
        program = Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
        listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixed Windows program
            [program, name, *change], cwd=folder, capture_output=True, check=True
        )
        return listed.stdout.split()[1:]

    icacls(".", "/grant", "*S-1-5-32-545:(OI)(CI)(RX)")
    direct, new = folder / "direct.csv", folder / "new.csv"
    direct.write_text("old", encoding="utf-8")
    rights = icacls(direct.name)
    assert any(right.endswith(b":(I)(RX)") for right in rights)
    client, _ = make_client()
    for path in (new, direct):
        client.to_csv(path, "districts")
        assert path.read_text(encoding="utf-8").startswith("id,name")
        assert icacls(path.name) == rights


def test_export_where_new_files_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that a refused folder raises at once and leaves the earlier file, and nothing else."""
    path = tmp_path / "d.csv"
    path.write_bytes(b"the earlier file")
    asked: list[object] = []

    def refuse(folder: object, *_args: object, **_kwargs: object) -> None:
        """This function refuses a folder, and fails the test when a second name is tried."""
        asked.append(folder)
        assert len(asked) == 1, "a second name was tried"
        raise PermissionError(errno.EACCES, "Access is denied", str(folder))

    client, _ = make_client()
    monkeypatch.setattr(os, "mkdir", refuse)
    with pytest.raises(PermissionError, match="Access is denied"):
        client.to_csv(path, "districts")
    assert path.read_bytes() == b"the earlier file"
    assert list(tmp_path.iterdir()) == [path]


def test_export_to_a_device() -> None:
    """This function checks that a device, which no file can replace, is written directly."""
    client, _ = make_client()
    for write in (client.to_csv, client.to_json):
        assert write(os.devnull, "districts") == Path(os.devnull)


@pytest.mark.parametrize("exists", [True, False])
def test_export_through_a_link(tmp_path: Path, exists: bool) -> None:
    """This function checks that a link stays a link, and that the file it points to is written, there before or not."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    target, link = folder / "data", tmp_path / "d.csv"
    if exists:
        target.write_text("old", encoding="utf-8")
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this account may not create links")
    client, _ = make_client()
    client.to_csv(link, "districts")
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8").startswith("id,name")
    assert list(folder.iterdir()) == [target]


@pytest.mark.skipif(os.name == "nt", reason="Windows has rights, not modes")
def test_export_keeps_the_mode_of_the_earlier_file(tmp_path: Path) -> None:
    """This function checks that a replaced file keeps its mode, and that a new one has that of any new file."""
    client, _ = make_client()
    direct, path = tmp_path / "direct.csv", tmp_path / "d.csv"
    direct.write_text("old", encoding="utf-8")
    client.to_csv(path, "districts")
    assert path.stat().st_mode == direct.stat().st_mode
    path.chmod(0o600)
    client.to_csv(path, "districts")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_export_refuses_a_read_only_file(tmp_path: Path) -> None:
    """This function checks that a read-only file is refused in its own name and stays as it was."""
    client, _ = make_client()
    path = tmp_path / "d.csv"
    path.write_bytes(b"the earlier file")
    path.chmod(0o400)
    if os.access(path, os.W_OK):
        pytest.skip("this account may write to a read-only file")
    with pytest.raises(PermissionError) as refused:
        client.to_csv(path, "districts")
    path.chmod(0o600)
    assert Path(refused.value.filename) == path
    assert path.read_bytes() == b"the earlier file"
    assert list(tmp_path.iterdir()) == [path]


def test_refused_excel_value_keeps_the_earlier_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that text a workbook cannot hold leaves the earlier workbook as it was."""
    client, _ = make_client()
    path = client.to_excel(tmp_path / "d.xlsx", "districts")
    before = path.read_bytes()
    bad = pd.DataFrame({"name": ["control character \x01"]})
    monkeypatch.setattr(client, "districts", lambda: bad)
    with pytest.raises(IllegalCharacterError):
        client.to_excel(path, "districts")
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_to_excel_rejects_too_many_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that more rows than a sheet holds raise an error that names the other formats."""
    monkeypatch.setattr(frames, "_EXCEL_ROWS", 4)
    client, _ = make_client()
    assert client.to_excel(tmp_path / "d.xlsx", "districts").exists()
    with pytest.raises(ValueError, match=r"holds 3 rows .* to_csv or to_parquet"):
        client.to_excel(tmp_path / "f.xlsx", "fuel_types")
    assert not (tmp_path / "f.xlsx").exists()


def test_writers_need_an_existing_folder(tmp_path: Path) -> None:
    """This function checks that a missing folder is an error that names it."""
    client, _ = make_client()
    with pytest.raises(OSError, match=r"non-existent directory.*missing"):
        client.to_json(tmp_path / "missing" / "d.json", "districts")


def test_to_excel_rejects_non_excel_suffix(tmp_path: Path) -> None:
    """This function checks that a ``.xls`` or ``.csv`` name is refused, as pandas refused it, not written."""
    client, _ = make_client()
    for name in ("f.xls", "f.csv"):
        with pytest.raises(ValueError, match="No engine for filetype"):
            client.to_excel(tmp_path / name, "districts")
        assert not (tmp_path / name).exists()


def test_writers_reject_unknown_dataset(tmp_path: Path) -> None:
    """This function checks that an unknown dataset name is a ValueError."""
    client, _ = make_client()
    with pytest.raises(ValueError, match="Unknown dataset 'prices'"):
        client.to_csv(tmp_path / "x.csv", "prices")


def test_request_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """This function checks that each request and its status are logged at DEBUG, without blank filters."""
    client, _ = make_client()
    with caplog.at_level(logging.DEBUG, logger="dgeg_fuel"):
        client._request("GetMunicipios", {"idDistrito": 11, "x": None})
    assert "GET GetMunicipios idDistrito=11" in caplog.text
    assert "x=" not in caplog.text
    assert "HTTP 200 for GetMunicipios" in caplog.text


def test_retry_is_logged_as_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a retried 5xx answer is logged at WARNING with the wait."""
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    answers = [FakeResponse(503, "busy", "text/plain"), FakeResponse(200, ok([]))]
    client, _ = make_client(routes={"X": lambda _p: answers.pop(0)})
    with caplog.at_level(logging.WARNING, logger="dgeg_fuel"):
        client._request("X")
    assert "Retrying GET X in 0.0s (attempt 2/4): HTTP 503" in caplog.text


def test_fetch_summaries_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that station searches and daily averages log each page and a summary."""
    monkeypatch.setattr(dgeg_client, "_STATION_PAGE", 2)
    monkeypatch.setattr(dgeg_client, "_PMD_PAGE", 2)
    client, _ = make_client()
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
    """This function checks that every export logs how many rows went where."""
    client, _ = make_client()
    path = tmp_path / "d.csv"
    with caplog.at_level(logging.INFO, logger="dgeg_fuel"):
        client.to_csv(path, "districts")
    assert f"Wrote 3 rows to {path}" in caplog.text
