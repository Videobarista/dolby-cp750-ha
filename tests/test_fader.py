"""Tests for the fader scale."""

from __future__ import annotations

import pytest

from custom_components.dolby_cp750.fader import fader_to_db, parse_fader


@pytest.mark.parametrize(
    ("raw", "db"),
    [
        (0, -90.0),
        (10, -70.0),
        (40, -10.0),
        (55, -5.0),
        (70, 0.0),
        (71, 0.3),
        (85, 5.0),
        (100, 10.0),
        (-5, -90.0),
        (150, 10.0),
    ],
)
def test_fader_to_db(raw: int, db: float) -> None:
    """The curve of manual figure 1-3: 20 dB per 1.0 up to 4.0, then 3 1/3 dB."""
    assert fader_to_db(raw) == db


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", 0),
        ("70", 70),
        ("100", 100),
        ("070", 70),
        ("101", None),
        ("-5", None),
        ("7.0", None),
        ("1000", None),
        ("9" * 5000, None),
        ("٧٠", None),  # Arabic-Indic digits are not ASCII
        ("", None),
        (None, None),
    ],
)
def test_parse_fader(raw: str | None, expected: int | None) -> None:
    """Only whole numbers from 0 to 100 are fader values."""
    assert parse_fader(raw) == expected
