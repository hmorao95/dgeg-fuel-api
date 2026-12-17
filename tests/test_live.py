"""Live smoke test against the real DGEG API (run with ``pytest -m live``)."""

from __future__ import annotations

import datetime as dt

import pytest

from dgeg_fuel import (
    DGEGFuel,
)
from dgeg_fuel import client as dgeg_client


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
        start=dgeg_client.EARLIEST_DAILY_AVERAGE, end=dgeg_client.EARLIEST_DAILY_AVERAGE
    )
    assert not first.empty
