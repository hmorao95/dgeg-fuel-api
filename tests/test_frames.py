"""This module tests :mod:`dgeg_fuel.frames`: tidy output and polars; no network."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For hiding polars from the import system
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For comparing frames and timestamps
import polars as pl  # For checking the polars frames
import pytest  # For patches, approximations and raised errors

from dgeg_fuel import client as dgeg_client  # For the client module's page size
from dgeg_fuel import (
    frames,  # For the daily-average measures
)
from fakes import (
    make_client,  # For a client on the fake session
    string_dtyped,  # For checking string dtypes
)

if TYPE_CHECKING:
    from pathlib import Path  # For the output paths

# --------------------------------------------------------------------------- #
# Tidy output, polars and incremental updates
# --------------------------------------------------------------------------- #


def test_tidy_daily_averages_melts_measures(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks daily averages: one row per date, fuel and measure (``variable``)."""
    monkeypatch.setattr(dgeg_client, "_PMD_PAGE", 2)
    client, _ = make_client()
    frame = client.daily_averages(start="2026-10-19", end="2026-10-26", tidy=True)
    assert frame.columns.tolist() == ["date", "fuel", "variable", "value", "unit"]
    assert frame["date"].dtype == "datetime64[ns]"
    assert frame["value"].dtype == "float64"
    assert string_dtyped(frame, ["fuel", "variable", "unit"])
    # 3 days x 2 fuels x 7 measures.
    assert len(frame) == 3 * 2 * len(frames._PMD_MEASURES)
    assert set(frame["variable"]) == set(frames._PMD_MEASURES)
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
    """This function checks station prices: date is updated_at; station_id and fuel identify."""
    client, _ = make_client()
    frame = client.stations(tidy=True)
    assert frame.columns.tolist() == ["date", "station_id", "fuel", "value", "unit"]
    assert frame["date"].dtype == "datetime64[ns]"
    assert string_dtyped(frame, ["station_id", "fuel", "unit"])
    assert frame["station_id"].tolist() == ["10001", "10001", "10002"]
    assert frame["unit"].tolist() == ["EUR/litro"] * 3
    assert frame["date"].iloc[0] == pd.Timestamp("2026-10-26 09:20")
    board = client.station_prices(10001, tidy=True)
    # Sorted by fuel: "GNC ..." sorts before "Gasóleo ..." (upper-case N).
    assert board["unit"].tolist() == ["EUR/kg", "EUR/litro", "EUR/litro"]
    # The default output is unchanged.
    assert "price" in client.stations().columns


def test_tidy_missing_unit_is_na() -> None:
    """This function checks that a price with no unit gets <NA>."""
    frame = pd.DataFrame(
        {
            "station_id": [1],
            "fuel": ["x"],
            "price": [1.0],
            "price_unit": [None],
            "updated_at": [pd.Timestamp("2026-01-01")],
        }
    )
    assert frames._tidy_prices(frame)["unit"].isna().all()


def test_as_polars(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that as_polars gives polars frames with the same columns, tidy or not."""
    client, _ = make_client()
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
    """This function checks that tidy flows through the writers; as_polars is refused there."""
    client, _ = make_client()
    path = client.to_parquet(tmp_path / "t.parquet", "stations", tidy=True)
    pd.testing.assert_frame_equal(pd.read_parquet(path), client.stations(tidy=True))
    with pytest.raises(ValueError, match="as_polars"):
        client.to_csv(tmp_path / "x.csv", "stations", as_polars=True)
