"""Config flow for the Dolby CP750 integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import ipaddress
import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    Cp750Client,
    Cp750ConnectionError,
    Cp750Identity,
    Cp750TimeoutError,
    async_identify_unit,
)
from .const import (
    CONF_FADER_RAMP,
    CONF_LINE_ENDING,
    CONF_MAX_FADER,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_SNMP_COMMUNITY,
    CONF_SNMP_ENABLED,
    CONF_SNMP_VERSION,
    DEFAULT_FADER_RAMP,
    DEFAULT_HOST,
    DEFAULT_MAX_FADER,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SNMP_COMMUNITY,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OID_SYS_DESCR,
    SNMP_PORT,
)
from .search import FoundUnit, async_find_units, search_targets
from .snmp import SNMP_V1, SNMP_V2C, VERSION_NAMES, SnmpClient, SnmpError

_LOGGER = logging.getLogger(__name__)

# Longest the search for units may keep the "Add integration" form waiting. A
# unit that does not make it can still be added by its address.
SEARCH_TIMEOUT = 15.0


def _user_schema(found: Mapping[str, FoundUnit] | None = None) -> vol.Schema:
    """Return the form for adding or reconfiguring a unit.

    Without anything found the address is a plain text field. Otherwise it is a
    list of the units that were found, in which another address can still be
    typed.
    """
    host_field: Any = str
    if found:
        host_field = SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(
                        value=host, label=f"{DEFAULT_NAME} {unit.identity.version} - {host}"
                    )
                    for host, unit in found.items()
                ],
                custom_value=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
    return vol.Schema(
        {
            vol.Required(CONF_HOST): host_field,
            vol.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
            vol.Required(CONF_SNMP_ENABLED, default=True): bool,
            vol.Optional(CONF_SNMP_COMMUNITY, default=DEFAULT_SNMP_COMMUNITY): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
    )


USER_SCHEMA = _user_schema()

# A host is an IP address or a DNS name (labels of letters, digits, hyphens and,
# for local names, underscores). Anything else, such as a URL or an address
# with a port, is refused before a connection is made.
_HOST_LABEL = r"(?!-)[A-Za-z0-9_-]{1,63}(?<!-)"
_HOSTNAME = re.compile(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*\.?")
# SNMP communities are sent as plain text; printable ASCII keeps them encodable.
_COMMUNITY = re.compile(r"[\x21-\x7e]{1,64}")

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): NumberSelector(
            NumberSelectorConfig(
                min=MIN_SCAN_INTERVAL,
                max=MAX_SCAN_INTERVAL,
                step=1,
                unit_of_measurement="s",
                mode=NumberSelectorMode.BOX,
            )
        ),
        vol.Required(CONF_MAX_FADER, default=DEFAULT_MAX_FADER): NumberSelector(
            NumberSelectorConfig(min=0, max=10, step=0.1, mode=NumberSelectorMode.BOX)
        ),
        vol.Required(CONF_FADER_RAMP, default=DEFAULT_FADER_RAMP): BooleanSelector(),
    }
)


def _valid_host(host: str) -> bool:
    """Return True for an IP address or a valid host name."""
    if not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return _HOSTNAME.fullmatch(host) is not None
    return True


def _input_errors(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Check the free text fields before anything is sent to the network."""
    errors: dict[str, str] = {}
    if not _valid_host(user_input[CONF_HOST]):
        errors[CONF_HOST] = "invalid_host"
    community = user_input.get(CONF_SNMP_COMMUNITY)
    if community and not _COMMUNITY.fullmatch(community):
        errors[CONF_SNMP_COMMUNITY] = "invalid_community"
    return errors


class CannotConnect(Exception):
    """Nothing answers on the control port."""


class NotCp750(Exception):
    """Something answers, but not like a CP750."""


class SnmpFailed(Exception):
    """The SNMP agent does not answer."""


@dataclass(frozen=True, slots=True)
class _Unit:
    """What validation found out about a unit."""

    host: str
    port: int
    identity: Cp750Identity
    line_ending: str
    snmp_version: str | None

    @property
    def unique_id(self) -> str:
        """Key entries by serial number; fall back to the address."""
        return self.identity.serial or self.host.lower()


async def _async_probe_snmp(host: str, community: str) -> str:
    """Return the SNMP version ("2c" or "1") the agent answers to."""
    for version in (SNMP_V2C, SNMP_V1):
        client = SnmpClient(host, community, version=version, port=SNMP_PORT)
        try:
            await client.get([OID_SYS_DESCR])
        except SnmpError as err:
            _LOGGER.debug("No SNMPv%s answer from %s: %s", VERSION_NAMES[version], host, err)
            continue
        return VERSION_NAMES[version]
    raise SnmpFailed


async def _async_identify(host: str, port: int) -> tuple[Cp750Identity, str]:
    """Identify the unit and find the line ending it answers to.

    A unit that is off fails right away; something that accepts the connection
    but answers none of the line endings is not a CP750.
    """
    try:
        return await async_identify_unit(
            lambda line_ending: Cp750Client(host, port, line_ending=line_ending)
        )
    except Cp750ConnectionError as err:
        raise CannotConnect from err
    except Cp750TimeoutError as err:
        raise NotCp750 from err


async def _async_validate(data: Mapping[str, Any]) -> _Unit:
    """Connect to the unit, identify it and check SNMP when enabled."""
    host = data[CONF_HOST]
    port = data[CONF_PORT]
    identity, line_ending = await _async_identify(host, port)

    snmp_version: str | None = None
    if data.get(CONF_SNMP_ENABLED):
        snmp_version = await _async_probe_snmp(
            host, data.get(CONF_SNMP_COMMUNITY) or DEFAULT_SNMP_COMMUNITY
        )
    return _Unit(
        host=host,
        port=port,
        identity=identity,
        line_ending=line_ending,
        snmp_version=snmp_version,
    )


def _entry_data(user_input: Mapping[str, Any], unit: _Unit) -> dict[str, Any]:
    """Build the config entry data."""
    snmp_enabled = bool(user_input.get(CONF_SNMP_ENABLED))
    return {
        CONF_HOST: unit.host,
        CONF_PORT: unit.port,
        CONF_SERIAL: unit.identity.serial,
        CONF_LINE_ENDING: unit.line_ending,
        CONF_SNMP_ENABLED: snmp_enabled,
        CONF_SNMP_COMMUNITY: user_input.get(CONF_SNMP_COMMUNITY) or DEFAULT_SNMP_COMMUNITY,
        CONF_SNMP_VERSION: unit.snmp_version,
    }


class Cp750ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for a Dolby CP750."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise the flow."""
        # What the search found, by address.
        self._found: dict[str, FoundUnit] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> Cp750OptionsFlow:
        """Return the options flow."""
        return Cp750OptionsFlow()

    async def _async_try(self, user_input: dict[str, Any], errors: dict[str, str]) -> _Unit | None:
        """Validate the input; fill ``errors`` and return None on failure."""
        errors.update(_input_errors(user_input))
        if errors:
            return None
        try:
            return await _async_validate(user_input)
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except NotCp750:
            errors["base"] = "not_cp750"
        except SnmpFailed:
            errors["base"] = "snmp_cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while validating the CP750")
            errors["base"] = "unknown"
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user pick a unit found on the network, or type its address."""
        errors: dict[str, str] = {}
        if user_input is None:
            self._found = await self._async_search()
        else:
            user_input = {**user_input, CONF_HOST: user_input[CONF_HOST].strip()}
            unit = await self._async_try(user_input, errors)
            if unit is not None:
                await self.async_set_unique_id(unit.unique_id)
                self._abort_if_unique_id_configured(
                    updates={CONF_HOST: unit.host, CONF_PORT: unit.port}
                )
                return self.async_create_entry(
                    title=DEFAULT_NAME, data=_entry_data(user_input, unit)
                )

        # Keep what was typed when the form comes back with an error. Until then
        # the first unit found is filled in, or else Dolby's factory address.
        suggested = user_input
        if suggested is None:
            suggested = {CONF_HOST: next(iter(self._found), DEFAULT_HOST)}
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_user_schema(self._found), suggested),
            errors=errors,
            description_placeholders={"found": str(len(self._found)), "default_host": DEFAULT_HOST},
        )

    async def _async_search(self) -> dict[str, FoundUnit]:
        """Search Home Assistant's own network for units, without ever failing.

        The search is a convenience: whatever goes wrong with it, the form has
        to come up so that the unit can be added by its address.
        """
        try:
            async with asyncio.timeout(SEARCH_TIMEOUT):
                return await self._async_find_new_units()
        except TimeoutError:
            _LOGGER.debug("The search for CP750 units took too long, going on without it")
        except Exception:
            _LOGGER.warning(
                "The search for CP750 units failed; a unit can still be added by its address",
                exc_info=True,
            )
        return {}

    async def _async_find_new_units(self) -> dict[str, FoundUnit]:
        """Return the units on the network that are not set up yet, by address."""
        interfaces = [
            f"{address['address']}/{address['network_prefix']}"
            for adapter in await network.async_get_adapters(self.hass)
            if adapter["enabled"]
            for address in adapter["ipv4"]
        ]
        # Units that are set up are left out before anything is sent to them.
        # An ignored unit can still be found and added.
        entries = self._async_current_entries(include_ignore=False)
        known_hosts = {entry.data.get(CONF_HOST) for entry in entries}
        known_ids = {entry.unique_id for entry in entries}
        targets = [host for host in search_targets(interfaces) if host not in known_hosts]
        return {
            host: unit
            for host, unit in (await async_find_units(targets)).items()
            if (unit.identity.serial or host) not in known_ids
        }

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or SNMP settings of an existing entry."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            user_input = {**user_input, CONF_HOST: user_input[CONF_HOST].strip()}
            unit = await self._async_try(user_input, errors)
            if unit is not None:
                data = _entry_data(user_input, unit)
                if entry.data.get(CONF_SERIAL):
                    await self.async_set_unique_id(unit.unique_id)
                    self._abort_if_unique_id_mismatch(reason="wrong_device")
                    return self.async_update_reload_and_abort(entry, data_updates=data)
                # Entry of a unit without a serial number: it is keyed by address.
                return self.async_update_reload_and_abort(
                    entry, unique_id=unit.unique_id, data_updates=data
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or dict(entry.data)
            ),
            errors=errors,
        )


class Cp750OptionsFlow(OptionsFlow):
    """Options: polling interval and fader protection."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show and save the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_MAX_FADER: round(float(user_input[CONF_MAX_FADER]), 1),
                    CONF_FADER_RAMP: bool(user_input[CONF_FADER_RAMP]),
                }
            )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
