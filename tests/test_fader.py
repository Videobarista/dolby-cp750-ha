"""Tests for the fader scale."""

from __future__ import annotations

import pytest

from custom_components.dolby_cp750.fader import fader_to_db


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
