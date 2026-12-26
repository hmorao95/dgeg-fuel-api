"""This module tests :mod:`dgeg_fuel.parsing`; no network."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the expected dates

import pytest  # For parameters and raised errors

from dgeg_fuel import (
    parsing,  # For the parsing helpers under test
)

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
    """This function checks that Portuguese price text becomes a float in euros and a unit."""
    assert parsing._parse_price(text) == expected


def test_normalise_ignores_case_accents_and_spaces() -> None:
    """This function checks that names match regardless of case, accents and repeated spaces."""
    assert parsing._normalise("  GASOLEO   simples ") == parsing._normalise(
        "Gasóleo simples"
    )


def test_as_list_flattens_fire_shapes() -> None:
    """This function checks that scalars, comma-separated strings and tuples all become flat lists."""
    assert parsing._as_list(None) == []
    assert parsing._as_list(3201) == [3201]
    assert parsing._as_list("3201, 2101,") == ["3201", "2101"]
    assert parsing._as_list(b"3201") == [b"3201"]
    assert parsing._as_list((3201, "Gasóleo simples")) == [3201, "Gasóleo simples"]


def test_to_date() -> None:
    """This function checks that dates parse from ISO text, pass through, and reject garbage."""
    default = dt.date(2026, 1, 1)
    assert parsing._to_date(None, default) == default
    assert parsing._to_date("2026-10-19", default) == dt.date(2026, 10, 19)
    assert parsing._to_date(
        dt.datetime(2026, 2, 3, 4, 5, tzinfo=dt.UTC), default
    ) == dt.date(2026, 2, 3)
    assert parsing._to_date(dt.date(2025, 5, 6), default) == dt.date(2025, 5, 6)
    with pytest.raises(ValueError, match="ISO date"):
        parsing._to_date("19/10/2026", default)
