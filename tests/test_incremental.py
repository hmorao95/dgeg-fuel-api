"""This module tests :mod:`dgeg_fuel.incremental`: update_csv and new_observations; no network."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For reading the updated CSV files
import pytest  # For parameters, approximations and raised errors
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from dgeg_fuel import (
    frames,  # For the daily-average measures
)
from fakes import (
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
