"""Fader scale of the Dolby CP750."""

from __future__ import annotations

from .const import FADER_MAX

# Manual section 1.2.4: from 0 to 4.0 the output level changes in 20 dB steps
# between -90 and -10 dB, from 4.0 to 10 in 3 1/3 dB steps between -10 and
# +10 dB (the manual misprints the upper end as -10). 7.0 is 0 dB.
_KNEE = 40
_KNEE_DB = -10.0
_MIN_DB = -90.0
_LOW_SLOPE = 2.0  # dB per protocol unit below the knee
_HIGH_SLOPE = 1 / 3  # dB per protocol unit above the knee


def parse_fader(raw: str | None) -> int | None:
    """Return a fader value reported by the unit, or None unless it is 0 to 100.

    Text from the unit is untrusted: anything else (a negative number, a huge
    number, garbage) counts as unknown, so it cannot reach the fader protection
    or the entity states.
    """
    if raw is None or len(raw) > 3 or not (raw.isascii() and raw.isdigit()):
        return None
    value = int(raw)
    return value if value <= FADER_MAX else None


def fader_to_db(raw: int) -> float:
    """Return the output level in dB for a fader value of 0 to 100."""
    value = max(0, min(FADER_MAX, raw))
    if value <= _KNEE:
        db = _MIN_DB + value * _LOW_SLOPE
    else:
        db = _KNEE_DB + (value - _KNEE) * _HIGH_SLOPE
    return round(db, 1)
