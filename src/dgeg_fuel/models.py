"""
This module holds the typed records returned by :class:`dgeg_fuel.DGEGFuel`.

:class:`Station` holds one station's details and price board, as read by
:meth:`dgeg_fuel.DGEGFuel.station`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from dataclasses import dataclass, field  # For the Station record
from typing import Any  # For loose price and hours types


@dataclass(frozen=True)
class Station:
    """
    This class holds one fuel station's details, as reported by ``GetDadosPosto``.

    Attributes:
        id (int): The station id (as in :meth:`DGEGFuel.stations`).
        name (str): Station name.
        brand (str | None): Brand, e.g. ``"GALP"``.
        usage (str | None): ``"Pública"`` (public) or a restricted use.
        station_type (str | None): Motorway, hypermarket or other.
        district (str | None): District name.
        municipality (str | None): Municipality name.
        address (str | None): Street address.
        locality (str | None): Town or parish.
        postal_code (str | None): Portuguese postal code (``NNNN-NNN``).
        latitude (float | None): WGS84 latitude.
        longitude (float | None): WGS84 longitude.
        direction (str | None): Carriageway direction (motorway stations).
        opening_hours (dict[str, str | None]): Hours for ``weekdays``,
            ``saturday``, ``sunday`` and ``holiday``.
        services (list[str]): On-site services (car wash, shop, ...).
        payment_methods (list[str]): Accepted payment methods.
        prices (list[dict[str, Any]]): One dict per fuel with ``fuel``,
            ``price`` (float, EUR), ``price_unit`` and ``updated_at``.
        other_services (str | None): Free-text extra services.
        notes (str | None): Free-text remarks (``None`` when the API sends "-").
    """

    id: int
    name: str
    brand: str | None = None
    usage: str | None = None
    station_type: str | None = None
    district: str | None = None
    municipality: str | None = None
    address: str | None = None
    locality: str | None = None
    postal_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    direction: str | None = None
    opening_hours: dict[str, str | None] = field(default_factory=dict)
    services: list[str] = field(default_factory=list)
    payment_methods: list[str] = field(default_factory=list)
    prices: list[dict[str, Any]] = field(default_factory=list)
    other_services: str | None = None
    notes: str | None = None
