"""Helpers that treat text from the unit as untrusted.

Everything a CP750 sends (protocol replies, SNMP strings) passes through
``clean_text`` before it is stored, shown or logged, so a misbehaving unit, or
something on the network pretending to be one, cannot put control characters
or escape sequences into logs, entity states or the device registry.
"""

from __future__ import annotations

import re

_WHITESPACE_CONTROL = re.compile(r"[\t\v\f]")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


def clean_text(raw: bytes) -> str:
    """Decode bytes from the unit to printable ASCII.

    NUL padding (which real units send) is dropped, tabs become spaces, and any
    other control character or non-ASCII byte is removed.
    """
    text = raw.decode("ascii", errors="replace").replace("\x00", "")
    text = _WHITESPACE_CONTROL.sub(" ", text)
    return _UNPRINTABLE.sub("", text).strip()


def mask_serial(serial: str | None) -> str:
    """Return a serial number for logs, with all but the last four characters hidden."""
    if not serial:
        return "unknown"
    if len(serial) <= 4:
        return "***"
    return f"***{serial[-4:]}"
