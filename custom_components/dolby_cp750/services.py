"""Actions of the Dolby CP750 integration."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, service

from .api import MAX_COMMAND_LENGTH, Cp750Error
from .const import DESTRUCTIVE_KEYS, DOMAIN, FADER_MAX, KEY_FADER, KEY_FADER_DELTA, PRESET_INPUTS

if TYPE_CHECKING:
    from . import Cp750ConfigEntry

SERVICE_SEND_COMMAND = "send_command"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_COMMAND = "command"
ATTR_ALLOW_DESTRUCTIVE = "allow_destructive"

# Fader commands go through the fader protection instead of straight to the unit.
FADER_KEYS = frozenset(
    {
        KEY_FADER,
        KEY_FADER_DELTA,
        *(f"cp750.sys.fader_preset_{suffix}" for suffix in PRESET_INPUTS),
    }
)
_FADER_ARGUMENT = re.compile(r"-?\d{1,3}")

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_COMMAND): vol.All(cv.string, vol.Length(max=MAX_COMMAND_LENGTH)),
        vol.Optional(ATTR_ALLOW_DESTRUCTIVE, default=False): cv.boolean,
    }
)


def _get_entry(hass: HomeAssistant, entry_id: str) -> Cp750ConfigEntry:
    """Return a loaded CP750 config entry or raise a validation error."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
            translation_placeholders={"entry_id": entry_id},
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"name": entry.title},
        )
    return entry


def _fader_value(key: str, argument: str) -> int:
    """Return the number of a fader command, or raise a validation error."""
    low = -FADER_MAX if key == KEY_FADER_DELTA else 0
    if _FADER_ARGUMENT.fullmatch(argument) and low <= int(argument) <= FADER_MAX:
        return int(argument)
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="invalid_fader_value",
        translation_placeholders={"parameter": key, "minimum": str(low), "maximum": str(FADER_MAX)},
    )


async def _async_send_command(call: ServiceCall) -> ServiceResponse:
    """Send one raw command line to the unit and return the reply lines.

    Only administrators reach this function: Home Assistant refuses everyone
    else (see async_setup_services). Commands that reset, restart or
    re-address the unit also need ``allow_destructive``, and fader commands
    keep to the fader protection.
    """
    entry = _get_entry(call.hass, call.data[ATTR_CONFIG_ENTRY_ID])
    command: str = call.data[ATTR_COMMAND].strip()
    if not command or not all(" " <= char <= "~" for char in command):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="invalid_command",
        )

    key, _, argument = command.partition(" ")
    key = key.lower()
    argument = argument.strip()
    if argument != "?" and key in DESTRUCTIVE_KEYS and not call.data[ATTR_ALLOW_DESTRUCTIVE]:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="destructive_command",
            translation_placeholders={"parameter": key},
        )
    fader_value = (
        _fader_value(key, argument) if argument not in ("", "?") and key in FADER_KEYS else None
    )

    coordinator = entry.runtime_data
    try:
        if fader_value is not None:
            lines = await coordinator.async_send_fader_command(key, fader_value)
        else:
            lines = await coordinator.async_send_raw(command)
    except Cp750Error as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"name": entry.title, "error": str(err)},
        ) from err
    return {"lines": [*lines]}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration's actions.

    Raw commands can change network settings or restart the unit, so
    send_command is an admin action: Home Assistant itself refuses every
    signed-in user who is not an administrator, before the command is even
    looked at. Automations and scripts still can run it, because they run
    without a signed-in user. The action addresses a unit by its config entry
    rather than by an entity, so it is a domain-level admin action; the
    admin_only option of entity actions does the same for entity actions.
    """
    service.async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_SEND_COMMAND,
        _async_send_command,
        schema=SEND_COMMAND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
