"""Diagnostics for the Dolby CP750 integration.

Besides the polled state, a download also contains the raw output of the
``status`` command and an SNMP walk of the Dolby subtree. That shows what the
firmware of a unit really reports, which helps to support units the
integration was not tested with.

Diagnostics are meant to be shared in public issues, so the address, serial
number, SNMP community, network settings, asset tag and MAC addresses are
redacted.
"""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from . import Cp750ConfigEntry
from .api import Cp750Error
from .const import (
    CONF_SERIAL,
    CONF_SNMP_COMMUNITY,
    KEY_IP_SETTING,
    KEY_SERIAL,
    OID_DOLBY_ENTERPRISE,
    REDACTED_OIDS,
)
from .snmp import NoValue, SnmpError, TimeTicks, as_text

TO_REDACT = {CONF_HOST, CONF_SERIAL, CONF_SNMP_COMMUNITY, KEY_IP_SETTING, KEY_SERIAL}
REDACTED = "**REDACTED**"

# Lines of the status output whose value is redacted.
_SENSITIVE_WORDS = ("serial", "ip_setting", "hostname", "mac", "asset")
_MAC_ADDRESS = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
_STATUS_KEY = re.compile(r"(?P<key>[^\s:]+)")


def _scrub(text: str) -> str:
    """Hide MAC addresses wherever they appear in a text."""
    return _MAC_ADDRESS.sub(REDACTED, text)


def _status_line(line: str) -> str:
    """Return a line of the status output with sensitive values hidden."""
    if any(word in line.lower() for word in _SENSITIVE_WORDS):
        match = _STATUS_KEY.match(line)
        return f"{match['key']} : {REDACTED}" if match else REDACTED
    return _scrub(line)


def _json_value(oid: str, value: Any) -> Any:
    """Make a decoded SNMP value JSON friendly and hide sensitive objects."""
    if oid in REDACTED_OIDS:
        return REDACTED
    if isinstance(value, NoValue):
        return value.name
    if isinstance(value, TimeTicks):
        return value.value
    if isinstance(value, bytes):
        return _scrub(as_text(value) or "")
    if isinstance(value, str):
        return _scrub(value)
    return value


def _error_text(err: Exception, host: str) -> str:
    """Return an error message without the address of the unit."""
    return f"failed: {str(err).replace(host, REDACTED)}"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: Cp750ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    identity = coordinator.identity
    host = coordinator.client.host

    result: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "firmware": identity.version if identity else None,
        "line_ending": coordinator.client.line_ending,
        "max_fader": coordinator.max_fader,
        "fader_ramp": coordinator.fader_ramp,
        "reachable": data.reachable,
        "values": async_redact_data(dict(data.values), TO_REDACT),
        "registered_parameters": coordinator.registered_keys,
        "unsupported_parameters": sorted(coordinator.unsupported),
        "snmp": {
            "enabled": coordinator.snmp_client is not None,
            "ok": data.snmp_ok,
            "values": {oid: _json_value(oid, value) for oid, value in data.snmp.items()},
        },
    }

    if not data.reachable:
        return result

    try:
        lines = await coordinator.client.send_raw("status")
    except Cp750Error as err:
        result["status_command"] = _error_text(err, host)
    else:
        result["status_command"] = [_status_line(line) for line in lines]

    if coordinator.snmp_client is not None:
        try:
            rows = await coordinator.snmp_client.walk(OID_DOLBY_ENTERPRISE)
        except SnmpError as err:
            result["snmp_walk"] = _error_text(err, host)
        else:
            result["snmp_walk"] = {oid: _json_value(oid, value) for oid, value in rows}

    return result
