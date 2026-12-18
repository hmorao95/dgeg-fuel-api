"""This module tests :mod:`dgeg_fuel.models`."""

from __future__ import annotations  # For postponed evaluation of annotations

from dgeg_fuel.models import Station  # For the record under test


def test_station_defaults() -> None:
    """This function checks that only id and name are required; the other fields start empty."""
    station = Station(id=1, name="Posto")
    assert station.brand is None
    assert station.notes is None
    assert station.prices == []
    assert station.services == []
    assert station.opening_hours == {}
