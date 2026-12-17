"""Tests for :mod:`dgeg_fuel.models`."""

from __future__ import annotations

from dgeg_fuel.models import Station


def test_station_defaults() -> None:
    """Only id and name are required; the other fields start empty."""
    station = Station(id=1, name="Posto")
    assert station.brand is None
    assert station.notes is None
    assert station.prices == []
    assert station.services == []
    assert station.opening_hours == {}
