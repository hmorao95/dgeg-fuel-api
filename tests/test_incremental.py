"""This module tests :mod:`dgeg_fuel.incremental`: update_csv and new_observations; no network."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For days counted from today
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For loose JSON types
)

import pandas as pd  # For reading the updated CSV files
import pytest  # For parameters, approximations and raised errors
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from dgeg_fuel import (
    frames,  # For the daily-average measures
)
from fakes import (
    FUELS,  # For the ids and names of the synthetic fuels
    NONE_FOUND,  # For the "Nenhum" answer
    STATION_ROWS,  # For the synthetic station rows
    FakeResponse,  # For a fake answer
    default_routes,  # For the fake API's routes
    make_client,  # For a client on the fake session
    ok,  # For the success envelope
    pmd_routes,  # For routes serving PMD pages
    pmd_row,  # For one PMD row
)

if TYPE_CHECKING:
    from pathlib import Path  # For the CSV paths

    from dgeg_fuel import DGEGFuel  # For the type of the client
    from fakes import FakeSession  # For the type of the fake session


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_daily_averages(tmp_path: Path, tidy: bool) -> None:
    """This function checks the first run, append-only-new, revision overwrite and an idempotent rerun."""
    csv = tmp_path / "pmd.csv"
    day1 = [pmd_row("2026-10-23", "Gasóleo simples", "1,975")]
    client, _ = make_client(routes=pmd_routes({"1": day1}))
    first = client.update_csv(csv, "daily_averages", tidy=tidy)
    assert len(first) == (len(frames._PMD_MEASURES) if tidy else 1)

    # A new day, plus a revised mean price for the stored day.
    day2 = [
        pmd_row("2026-10-23", "Gasóleo simples", "1,985"),
        pmd_row("2026-10-24", "Gasóleo simples", "1,974"),
    ]
    client, _ = make_client(routes=pmd_routes({"1": day2}))
    changed = client.update_csv(csv, "daily-averages", tidy=tidy)
    # Untidy: 1 revised row + 1 new row. Tidy: mean_price and mean_price_4dp
    # revised on the 23rd + every measure of the 24th.
    assert len(changed) == (2 + len(frames._PMD_MEASURES) if tidy else 2)
    stored = pd.read_csv(csv)
    assert len(stored) == (2 * len(frames._PMD_MEASURES) if tidy else 2)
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
    client, _ = make_client(routes=pmd_routes({"1": day2[1:]}))
    assert client.update_csv(csv, "daily_averages", tidy=tidy).empty
    assert csv.read_bytes() == before


def test_update_csv_stations_logs_price_changes(tmp_path: Path) -> None:
    """This function checks that station prices form a log: a new updated_at appends, ids round-trip."""
    csv = tmp_path / "prices.csv"
    client, _ = make_client()
    assert len(client.update_csv(csv, "stations")) == 3
    assert client.update_csv(csv, "stations").empty

    routes = default_routes()
    moved = [dict(r) for r in STATION_ROWS]
    moved[1] |= {"Preco": "1,879 €", "DataAtualizacao": "2026-10-27 08:00"}
    routes["PesquisarPostos"] = lambda _p: FakeResponse(200, ok(moved))
    client, _ = make_client(routes=routes)
    changed = client.update_csv(csv, "stations")
    assert changed["price"].tolist() == pytest.approx([1.879])
    stored = pd.read_csv(csv)
    assert len(stored) == 4
    assert stored[stored["station_id"] == 10002]["price"].tolist() == pytest.approx(
        [1.869, 1.879]
    )


def test_update_csv_adds_the_stations_of_another_filter(tmp_path: Path) -> None:
    """This function checks that a run without the filter of the earlier runs adds the other stations and keeps the stored ones."""
    csv = tmp_path / "prices.csv"
    client, _ = make_client()
    client.update_csv(csv, "stations", fuels=2101)
    before = pd.read_csv(csv)
    assert len(client.update_csv(csv, "stations")) == 2
    stored = pd.read_csv(csv)
    assert len(stored) == 3
    assert stored[stored["fuel"] == DIESEL].reset_index(drop=True).equals(before)


def test_new_observations_frame_path_and_revisions(tmp_path: Path) -> None:
    """This function checks that new_observations works on frames and paths; revisions are optional."""
    routes = pmd_routes({"1": [pmd_row("2026-10-23", "Gasóleo simples", "1,975")]})
    client, _ = make_client(routes=routes)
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
    """This function checks that a catalogue has no time key to upsert on."""
    client, _ = make_client()
    with pytest.raises(ValueError, match="time key"):
        client.update_csv(tmp_path / "f.csv", "fuel_types")


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_refuses_the_other_shape(tmp_path: Path, tidy: bool) -> None:
    """This function checks that a CSV in the other shape (tidy or not) raises and is left untouched."""
    csv = tmp_path / "pmd.csv"
    day = [pmd_row("2026-10-23", "Gasóleo simples", "1,975")]
    client, _ = make_client(routes=pmd_routes({"1": day}))
    client.update_csv(csv, "daily_averages", tidy=tidy)
    before = csv.read_bytes()
    stored = "tidy" if tidy else "default"
    with pytest.raises(SchemaChangeError, match="do not have the columns"):
        client.update_csv(csv, "daily_averages", tidy=not tidy)
    with pytest.raises(ValueError, match=f"holds a {stored} extract"):
        client.new_observations(pd.read_csv(csv), tidy=not tidy)
    assert csv.read_bytes() == before


def test_update_csv_writes_sorted_reproducible_bytes(tmp_path: Path) -> None:
    """This function checks that the first run is sorted by key, with LF endings, and a rewrite gives the same bytes."""
    csv = tmp_path / "pmd.csv"
    rows = [
        pmd_row("2026-10-24", "Gasóleo simples", "1,974"),
        pmd_row("2026-10-23", "Gasóleo simples", "1,975"),
    ]
    client, _ = make_client(routes=pmd_routes({"1": rows}))
    client.update_csv(csv, "daily_averages")
    first = csv.read_bytes()
    assert b"\r\n" not in first
    assert pd.read_csv(csv)["date"].tolist() == ["2026-10-23", "2026-10-24"]
    csv.unlink()
    client.update_csv(csv, "daily_averages")
    assert csv.read_bytes() == first


def test_update_csv_empty_file_is_a_first_run(tmp_path: Path) -> None:
    """This function checks that a zero-byte CSV is treated like a missing one."""
    csv = tmp_path / "pmd.csv"
    csv.write_bytes(b"")
    day = [pmd_row("2026-10-23", "Gasóleo simples", "1,975")]
    client, _ = make_client(routes=pmd_routes({"1": day}))
    assert len(client.update_csv(csv, "daily_averages")) == 1
    assert len(pd.read_csv(csv)) == 1


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_replaces_stored_zero_prices(tmp_path: Path, tidy: bool) -> None:
    """This function checks that zeros stored by earlier versions become blanks once their day is fetched."""
    csv = tmp_path / "pmd.csv"
    fuel = "Gasóleo simples"
    rows = [
        pmd_row("2015-09-03", fuel, "1,100"),
        pmd_row("2015-09-04", fuel, "0,000") | {"PrecoMedioC4": "0,0000 €"},
    ]
    client, _ = make_client(routes=pmd_routes({"1": rows}))
    # What earlier versions wrote: every missing figure as 0.
    column = "value" if tidy else "mean_price"
    figures = [column] if tidy else [column, "mean_price_4dp"]
    old = client.daily_averages(tidy=tidy)
    old.fillna(dict.fromkeys(figures, 0)).to_csv(csv, index=False)
    assert (pd.read_csv(csv)[column] == 0).any()
    assert len(client.new_observations(csv, tidy=tidy)) == (2 if tidy else 1)
    assert len(client.update_csv(csv, "daily_averages", tidy=tidy)) == (
        2 if tidy else 1
    )
    stored = pd.read_csv(csv)
    assert not (stored[column] == 0).any()
    assert stored[column].isna().sum() == (2 if tidy else 1)
    assert client.new_observations(csv, tidy=tidy).empty
    assert client.update_csv(csv, "daily_averages", tidy=tidy).empty


# --------------------------------------------------------------------------- #
# The dates an update of the daily averages asks for
# --------------------------------------------------------------------------- #
DIESEL, HEATING, PETROL = (
    "Gasóleo simples",
    "Gasóleo de aquecimento",
    "Gasolina simples 95",
)
TODAY = dt.datetime.now(tz=dt.UTC).date()


def _ago(days: int) -> dt.date:
    """This function returns the day ``days`` before today."""
    return TODAY - dt.timedelta(days=days)


def _daily_client(
    ended: dict[str, dt.date] | None = None,
) -> tuple[DGEGFuel, FakeSession]:
    """This function builds a client whose PMD endpoint has a row per fuel and day, up to yesterday or the day in ``ended``."""
    names = {str(f["Id"]): str(f["Descritivo"]) for f in FUELS[:3]}

    def pmd(params: dict[str, str]) -> FakeResponse:
        first = dt.date.fromisoformat(params["dataIni"])
        last = min(dt.date.fromisoformat(params["dataFim"]), _ago(1))
        size, page = int(params["qtdPorPagina"]), int(params["pagina"])
        days = [first + dt.timedelta(days=n) for n in range((last - first).days + 1)]
        asked = [
            names[i] for i in params["idsTiposComb"].split(",") if i
        ] or names.values()
        rows: list[dict[str, Any]] = [
            pmd_row(day.isoformat(), fuel, "1,900")
            for day in days[(page - 1) * size : page * size]
            for fuel in asked
            if day <= (ended or {}).get(fuel, TODAY)
        ]
        return FakeResponse(200, ok(rows) if rows else NONE_FOUND)

    return make_client(routes=default_routes() | {"PMD": pmd})


def _asked(session: FakeSession) -> list[tuple[str, dt.date, dt.date]]:
    """This function returns the fuels, first day and last day of each PMD request."""
    return [
        (
            p["idsTiposComb"],
            dt.date.fromisoformat(p["dataIni"]),
            dt.date.fromisoformat(p["dataFim"]),
        )
        for endpoint, p in session.calls
        if endpoint == "PMD"
    ]


def _days(path: Path, fuel: str) -> list[str]:
    """This function returns the days a CSV holds for a fuel, once each, in order."""
    stored = pd.read_csv(path)
    return sorted(set(stored.loc[stored["fuel"] == fuel, "date"]))


def _every_day(first: int, last: int = 1) -> list[str]:
    """This function lists the days from ``first`` to ``last`` days ago."""
    return [_ago(n).isoformat() for n in range(first, last - 1, -1)]


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_after_a_pause_leaves_no_hole(tmp_path: Path, tidy: bool) -> None:
    """This function checks that an update of a file last updated 60 days ago starts 30 days before its last day."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(
        csv, "daily_averages", fuels=2101, start=_ago(200), end=_ago(60), tidy=tidy
    )
    session.calls.clear()
    client.update_csv(csv, "daily_averages", fuels=2101, tidy=tidy)
    assert _asked(session) == [("2101", _ago(90), TODAY)]
    assert _days(csv, DIESEL) == _every_day(200)
    # Run again: nothing to add.
    assert client.update_csv(csv, "daily_averages", fuels=2101, tidy=tidy).empty


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_added_fuel_starts_with_the_file(tmp_path: Path, tidy: bool) -> None:
    """This function checks that a fuel new to the file is fetched from the file's first day, in its own request."""
    csv, whole = tmp_path / "pmd.csv", tmp_path / "whole.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(200), tidy=tidy)
    session.calls.clear()
    # An iterator can be read only once; the update needs the fuels twice.
    fuels = iter([DIESEL, PETROL])
    changed = client.update_csv(csv, "daily_averages", fuels=fuels, tidy=tidy)
    assert _asked(session) == [
        ("2101,3201", _ago(31), TODAY),
        ("3201", _ago(200), _ago(32)),
    ]
    assert set(changed["fuel"]) == {PETROL}
    assert changed["date"].is_monotonic_increasing or tidy
    client.update_csv(
        whole, "daily_averages", fuels=[2101, 3201], start=_ago(200), tidy=tidy
    )
    assert csv.read_bytes() == whole.read_bytes()
    session.calls.clear()
    assert client.update_csv(csv, "daily_averages", fuels=[2101, 3201], tidy=tidy).empty
    assert len(_asked(session)) == 1


def test_update_csv_without_fuels_completes_every_new_one(tmp_path: Path) -> None:
    """This function checks that a file of one fuel, updated without ``fuels``, gets all of them from its first day."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(100))
    session.calls.clear()
    client.update_csv(csv, "daily_averages")
    assert _asked(session)[0] == ("", _ago(31), TODAY)
    assert _asked(session)[1:] == [("3201,2155", _ago(100), _ago(32))]
    for fuel in (DIESEL, HEATING, PETROL):
        assert _days(csv, fuel) == _every_day(100)


def test_update_csv_fuel_left_behind(tmp_path: Path) -> None:
    """This function checks that a fuel left out of recent updates is completed from the day after its own last one."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", start=_ago(200), end=_ago(100))
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(100))
    session.calls.clear()
    client.update_csv(csv, "daily_averages", fuels=[2101, 3201])
    assert _asked(session) == [
        ("2101,3201", _ago(31), TODAY),
        ("3201", _ago(99), _ago(32)),
    ]
    assert _days(csv, PETROL) == _every_day(200)


def test_update_csv_added_fuel_that_ended(tmp_path: Path) -> None:
    """This function checks that an added fuel with no recent rows gets its history once."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client(ended={PETROL: _ago(150)})
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(200))
    client.update_csv(csv, "daily_averages", fuels=[2101, 3201])
    assert _days(csv, PETROL) == _every_day(200, 150)
    # A later run asks only for the days after the last one, not for its history.
    session.calls.clear()
    assert client.update_csv(csv, "daily_averages", fuels=[2101, 3201]).empty
    assert _asked(session) == [
        ("2101,3201", _ago(31), TODAY),
        ("3201", _ago(149), _ago(32)),
    ]


def test_update_csv_fuel_left_behind_that_ended(tmp_path: Path) -> None:
    """This function checks that a fuel left out of recent updates is completed though it has no recent row."""
    csv = tmp_path / "pmd.csv"
    client, _ = _daily_client(ended={PETROL: _ago(60)})
    client.update_csv(csv, "daily_averages", start=_ago(200), end=_ago(100))
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(99))
    client.update_csv(csv, "daily_averages", fuels=[2101, 3201])
    assert _days(csv, PETROL) == _every_day(200, 60)


def test_update_csv_keeps_to_the_first_day_of_the_file(tmp_path: Path) -> None:
    """This function checks that a file shorter than 30 days does not grow backwards."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(5))
    session.calls.clear()
    assert client.update_csv(csv, "daily_averages", fuels=2101).empty
    assert _asked(session) == [("2101", _ago(5), TODAY)]
    # An end before the file's first day asks for the 30 days before that end.
    client.update_csv(csv, "daily_averages", fuels=2101, end=_ago(50))
    assert _asked(session)[-1] == ("2101", _ago(80), _ago(50))


def test_update_csv_counts_back_from_today_at_the_latest(tmp_path: Path) -> None:
    """This function checks that a stored day in the future does not move the window past today."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(200))
    text = csv.read_text(encoding="utf-8")
    csv.write_text(
        text.replace(_ago(1).isoformat(), _ago(-300).isoformat()), encoding="utf-8"
    )
    session.calls.clear()
    client.update_csv(csv, "daily_averages", fuels=2101)
    assert _asked(session) == [("2101", _ago(30), TODAY)]


def test_update_csv_start_given_warns_of_a_gap(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that ``start`` is kept to, and that a warning names what it leaves out."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(200), end=_ago(60))
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(59), end=_ago(55))
    assert not caplog.text
    session.calls.clear()
    client.update_csv(csv, "daily_averages", fuels=[2101, 3201], start=_ago(10))
    assert _asked(session) == [("2101,3201", _ago(10), TODAY)]
    assert f"{DIESEL} (from {_ago(54)})" in caplog.text
    assert f"{PETROL} (from {_ago(200)})" in caplog.text
    assert f"start={_ago(200)}" in caplog.text


@pytest.mark.parametrize("tidy", [False, True])
def test_new_observations_after_a_pause(tmp_path: Path, tidy: bool) -> None:
    """This function checks that new_observations covers the same days as update_csv, for a frame and a path."""
    client, _ = _daily_client()
    old = client.daily_averages(2101, start=_ago(200), end=_ago(60), tidy=tidy)
    csv = tmp_path / "pmd.csv"
    old.to_csv(csv, index=False)
    for existing in (old, csv):
        new = client.new_observations(existing, fuels=[2101, 3201], tidy=tidy)
        for fuel, days in ((DIESEL, _every_day(59)), (PETROL, _every_day(200))):
            dates = new.loc[new["fuel"] == fuel, "date"].dt.strftime("%Y-%m-%d")
            assert sorted(set(dates)) == days
        order = ["fuel", "variable", "date"] if tidy else ["date", "fuel"]
        assert new.equals(new.sort_values(order, ignore_index=True))


def test_update_csv_fuel_missing_from_the_catalogue(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a new fuel that cannot be asked for by name is named in a warning."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.update_csv(csv, "daily_averages", fuels=2101, start=_ago(100))
    session.routes["GetTiposCombustiveis"] = lambda _p: FakeResponse(200, ok(FUELS[:2]))
    client.update_csv(csv, "daily_averages")
    assert _days(csv, HEATING) == _every_day(100)
    assert _days(csv, PETROL) == _every_day(31)
    assert f"{PETROL} (from {_ago(100)})" in caplog.text


def test_update_csv_refuses_a_file_of_station_prices(tmp_path: Path) -> None:
    """This function checks that a file of another dataset is refused and left as it was."""
    csv = tmp_path / "prices.csv"
    client, _ = _daily_client()
    client.update_csv(csv, "stations")
    before = csv.read_bytes()
    with pytest.raises(SchemaChangeError):
        client.update_csv(csv, "daily_averages", fuels=2101)
    assert csv.read_bytes() == before


def test_new_observations_of_a_file_without_rows(tmp_path: Path) -> None:
    """This function checks that a file with a header only is filled as on a first run."""
    csv = tmp_path / "pmd.csv"
    client, session = _daily_client()
    client.daily_averages(2101).head(0).to_csv(csv, index=False)
    session.calls.clear()
    assert not client.new_observations(csv, fuels=2101).empty
    assert _asked(session) == [("2101", _ago(30), TODAY)]
