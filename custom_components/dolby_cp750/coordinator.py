"""Data update coordinator for the Dolby CP750 integration."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api import Cp750Client, Cp750ConnectionError, Cp750Error, Cp750Identity, Cp750TimeoutError
from .const import (
    CONF_FADER_RAMP,
    CONF_MAX_FADER,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    DEFAULT_FADER_RAMP,
    DEFAULT_MAX_FADER,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FADER_MAX,
    FAST_KEYS,
    KEY_FADER,
    KEY_FADER_DELTA,
    KEY_INPUT_MODE,
    KEY_MUTE,
    MANUFACTURER,
    MAX_MISSES,
    MODEL,
    OID_SYS_UPTIME,
    RAMP_INTERVAL,
    RAMP_STEP,
    SLOW_POLL_INTERVAL,
    SNMP_STATUS_OIDS,
)
from .fader import parse_fader
from .sanitize import mask_serial
from .snmp import NoValue, SnmpClient, SnmpError, TimeTicks, as_text

if TYPE_CHECKING:
    from . import Cp750ConfigEntry

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class Cp750Data:
    """Snapshot of everything the entities show."""

    reachable: bool = False
    # Protocol parameter (lower case) -> value as reported by the unit.
    values: dict[str, str] = field(default_factory=dict)
    snmp_ok: bool = False
    # OID -> int or str; None when the agent does not have the object.
    snmp: dict[str, int | str | None] = field(default_factory=dict)
    boot_time: datetime | None = None
    # Parameters the unit did not answer; part of the data so that a change
    # makes the entities update.
    unsupported: frozenset[str] = frozenset()


class Cp750Coordinator(DataUpdateCoordinator[Cp750Data]):
    """Poll one CP750 over its ASCII protocol and, optionally, SNMP.

    A unit that is switched off is normal in a projection booth: the poll then
    succeeds with ``reachable=False`` so the entities show the unit as off
    instead of the integration failing. That is logged at debug level only.
    """

    config_entry: Cp750ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: Cp750ConfigEntry,
        client: Cp750Client,
        snmp_client: SnmpClient | None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
            always_update=False,
        )
        self.client = client
        self.snmp_client = snmp_client
        self.identity: Cp750Identity | None = None
        self.unsupported: set[str] = set()
        self._keys: Counter[str] = Counter()
        self._misses: dict[str, int] = {}
        self._slow_due = 0.0
        self._identified_connection = 0
        self._wrong_device = False
        self._was_reachable: bool | None = None
        self._snmp_was_ok: bool | None = None
        # Fader protection (options), in protocol units.
        self.max_fader = max(
            0,
            min(FADER_MAX, round(entry.options.get(CONF_MAX_FADER, DEFAULT_MAX_FADER) * 10)),
        )
        self.fader_ramp: bool = entry.options.get(CONF_FADER_RAMP, DEFAULT_FADER_RAMP)
        self._fader_request = 0
        self.device_info = self._build_device_info()

    @property
    def unique_base(self) -> str:
        """Return the prefix for unique IDs and the device identifier."""
        return self.config_entry.unique_id or self.config_entry.entry_id

    @property
    def registered_keys(self) -> list[str]:
        """Return the protocol parameters entities currently ask for."""
        return sorted(self._keys)

    def _build_device_info(self) -> DeviceInfo:
        identity = self.identity
        serial = (identity.serial if identity else None) or self.config_entry.data.get(CONF_SERIAL)
        return DeviceInfo(
            identifiers={(DOMAIN, self.unique_base)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=self.config_entry.title,
            sw_version=identity.version if identity else None,
            serial_number=serial,
        )

    @callback
    def async_register_key(self, key: str) -> Callable[[], None]:
        """Poll ``key`` while the returned callback has not been called."""
        self._keys[key] += 1

        @callback
        def _unregister() -> None:
            self._keys[key] -= 1
            if self._keys[key] <= 0:
                del self._keys[key]

        return _unregister

    def is_supported(self, key: str) -> bool:
        """Return False for parameters the unit did not answer."""
        return key not in self.unsupported

    # ------------------------------------------------------------------
    # Setup and identification
    # ------------------------------------------------------------------

    async def _async_setup(self) -> None:
        """Identify the unit; an unreachable unit is not an error."""
        try:
            await self._async_identify()
        except Cp750Error as err:
            _LOGGER.debug(
                "CP750 at %s is not reachable during setup, it will show as off: %s",
                self.client.host,
                err,
            )
        if self._wrong_device:
            await self.client.disconnect()
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="wrong_device",
                translation_placeholders={"host": self.client.host},
            )

    async def _async_identify(self) -> None:
        """Read version and serial number once for every new connection."""
        await self.client.connect()
        if self._identified_connection == self.client.connection_count:
            return
        identity = await self.client.identify()
        self._identified_connection = self.client.connection_count

        expected = self.config_entry.data.get(CONF_SERIAL)
        if expected and identity.serial and identity.serial != expected:
            if not self._wrong_device:
                _LOGGER.error(
                    "The CP750 at %s has serial number %s, but this entry was set up for "
                    "serial number %s; it will not be controlled until the address is "
                    "corrected with Reconfigure",
                    self.client.host,
                    mask_serial(identity.serial),
                    mask_serial(expected),
                )
                self._async_create_wrong_device_issue()
            self._wrong_device = True
            return
        # The right unit answers: clear an issue left by an earlier setup or run.
        ir.async_delete_issue(self.hass, DOMAIN, self.wrong_device_issue_id)
        self._wrong_device = False

        if identity != self.identity:
            self.identity = identity
            self.device_info = self._build_device_info()
            self._async_update_device_registry()

    @property
    def wrong_device_issue_id(self) -> str:
        """Return the ID of the repair issue for a different unit at the address."""
        return f"wrong_device_{self.config_entry.entry_id}"

    @callback
    def _async_create_wrong_device_issue(self) -> None:
        """Tell the user in Repairs that the address leads to another unit."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self.wrong_device_issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="wrong_device",
            translation_placeholders={
                "name": self.config_entry.title,
                "host": self.client.host,
            },
        )

    @callback
    def _async_update_device_registry(self) -> None:
        """Store a changed firmware version or serial number on the device."""
        registry = dr.async_get(self.hass)
        identifier = (DOMAIN, self.unique_base)
        # Look the device up through the entry: identifiers are only unique per
        # config entry, and this works on every supported Home Assistant release.
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if identifier in device.identifiers:
                registry.async_update_device(
                    device.id,
                    sw_version=self.device_info.get("sw_version"),
                    serial_number=self.device_info.get("serial_number"),
                )

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> Cp750Data:
        """Read the unit; an unreachable unit is reported, not raised."""
        previous = self.data
        values: dict[str, str] = dict(previous.values) if previous else {}
        boot_time = previous.boot_time if previous else None

        try:
            await self._async_identify()
            if self._wrong_device:
                raise Cp750ConnectionError("A different CP750 answers at this address")
            await self._async_poll(values)
        except Cp750Error as err:
            await self.client.disconnect()
            if self._was_reachable is not False:
                # Logged once; a unit that is switched off is a normal situation.
                _LOGGER.info(
                    "%s at %s is not responding, showing it as off: %s",
                    self.config_entry.title,
                    self.client.host,
                    err,
                )
            self._was_reachable = False
            return Cp750Data(
                reachable=False,
                values=values,
                boot_time=boot_time,
                unsupported=frozenset(self.unsupported),
            )

        if self._was_reachable is False:
            _LOGGER.info("%s at %s is responding again", self.config_entry.title, self.client.host)
        self._was_reachable = True

        data = Cp750Data(
            reachable=True,
            values=values,
            boot_time=boot_time,
            unsupported=frozenset(self.unsupported),
        )
        if self.snmp_client is not None:
            await self._async_poll_snmp(data)
        return data

    async def _async_poll(self, values: dict[str, str]) -> None:
        """Read the fast parameters, and the slow ones when they are due."""
        # Every firmware answers the fader. No answer means the unit is gone.
        values[KEY_FADER] = await self.client.query(KEY_FADER)

        now = self.hass.loop.time()
        slow_keys = [
            key for key in self._keys if key not in FAST_KEYS and key not in self.unsupported
        ]
        keys = [key for key in FAST_KEYS if key != KEY_FADER and key not in self.unsupported]
        if now >= self._slow_due or any(key not in values for key in slow_keys):
            keys.extend(slow_keys)
            self._slow_due = now + SLOW_POLL_INTERVAL

        for key in keys:
            try:
                values[key] = await self.client.query(key)
            except Cp750TimeoutError:
                await self._async_handle_miss(key)
                continue
            self._misses.pop(key, None)

    async def _async_handle_miss(self, key: str) -> None:
        """Count a parameter that got no answer; give up on it after a few polls."""
        # Make sure the unit itself is still there; this raises when it is not.
        await self.client.query(KEY_FADER)
        misses = self._misses.get(key, 0) + 1
        if misses < MAX_MISSES:
            self._misses[key] = misses
            return
        self._misses.pop(key, None)
        self.unsupported.add(key)
        _LOGGER.warning(
            "The CP750 at %s does not answer %s; entities that use it are unavailable "
            "until the integration is reloaded",
            self.client.host,
            key,
        )

    async def _async_poll_snmp(self, data: Cp750Data) -> None:
        """Read the status objects of the CP750 MIB."""
        if self.snmp_client is None:
            return
        try:
            result = await self.snmp_client.get(SNMP_STATUS_OIDS)
        except SnmpError as err:
            if self._snmp_was_ok is not False:
                _LOGGER.warning(
                    "No SNMP status from %s, SNMP entities are unavailable: %s",
                    self.client.host,
                    err,
                )
            self._snmp_was_ok = False
            return
        if self._snmp_was_ok is False:
            _LOGGER.info("SNMP status from %s is available again", self.client.host)
        self._snmp_was_ok = True

        data.snmp_ok = True
        data.snmp = {oid: _plain(value) for oid, value in result.items()}
        data.boot_time = _boot_time(result.get(OID_SYS_UPTIME), data.boot_time)

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @property
    def known_off(self) -> bool:
        """Return True when the last poll found the unit switched off or unreachable."""
        return self.data is not None and not self.data.reachable

    def _command_failed(self, err: Cp750Error) -> HomeAssistantError:
        """Return the error for a command that could not be sent to a unit that is on."""
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"name": self.config_entry.title, "error": str(err)},
        )

    async def async_set(self, key: str, value: str | int) -> str | None:
        """Set a parameter and show the value the unit reports back.

        Returns the reported value. Pressing a control while the unit is known
        to be switched off is normal operation: that is logged at debug level,
        returns None and the next poll shows the truth. A command that fails
        while the unit should answer raises a translated HomeAssistantError, and
        so does any command while a different CP750 answers at the address.
        """
        if self._wrong_device:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="wrong_device",
                translation_placeholders={"host": self.client.host},
            )
        try:
            reported = {key: await self.client.set(key, value)}
            if key == KEY_INPUT_MODE:
                # A new input can bring its own fader preset.
                for extra in (KEY_FADER, KEY_MUTE):
                    reported[extra] = await self.client.query(extra)
        except Cp750Error as err:
            await self.async_request_refresh()
            if self.known_off:
                _LOGGER.debug("Not set %s to %s: %s is off: %s", key, value, self.client.host, err)
                return None
            raise self._command_failed(err) from err

        if reported[key] != str(value) and value != "last":
            _LOGGER.debug("The CP750 kept %s at %s instead of %s", key, reported[key], value)
        if self.data is not None:
            self.async_set_updated_data(
                replace(self.data, reachable=True, values={**self.data.values, **reported})
            )
        return reported[key]

    async def _async_read_fader(self) -> int | None:
        """Read the current fader value from the unit.

        Returns None when the unit is known to be off, so the action is skipped
        quietly. Raises a translated HomeAssistantError when a unit that should
        answer does not, or reports a value outside 0-100: such a value counts
        as unknown, so a misbehaving unit cannot steer the fader protection.
        """
        try:
            raw = await self.client.query(KEY_FADER)
        except Cp750Error as err:
            if self.known_off:
                _LOGGER.debug("Could not read the fader of %s: %s", self.client.host, err)
                return None
            raise self._command_failed(err) from err
        value = parse_fader(raw)
        if value is None:
            _LOGGER.debug("Ignoring fader value %r from %s", raw[:20], self.client.host)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="fader_unknown",
                translation_placeholders={"name": self.config_entry.title},
            )
        return value

    async def async_set_fader(self, target: int, current: int | None = None) -> None:
        """Move the main fader, never above the maximum set in the options.

        With ramping on, an increase of more than 1.0 goes up in steps of 1.0 so
        a slider dragged to 10 does not hit the room at once. Decreases are never
        delayed. A newer fader request stops a ramp that is still running.
        """
        target = max(0, min(target, self.max_fader))
        self._fader_request += 1
        request = self._fader_request
        if self.fader_ramp:
            if current is None:
                current = await self._async_read_fader()
                if current is None:
                    return
            while target - current > RAMP_STEP:
                current += RAMP_STEP
                if await self.async_set(KEY_FADER, current) != str(current):
                    # The unit refused the step or is gone: stop here.
                    return
                await asyncio.sleep(RAMP_INTERVAL)
                if request != self._fader_request:
                    _LOGGER.debug("Fader ramp to %s replaced by a newer request", target)
                    return
        await self.async_set(KEY_FADER, target)

    async def async_step_fader(self, delta: int) -> None:
        """Move the fader by ``delta`` steps of 0.1, starting from its current value."""
        current = await self._async_read_fader()
        if current is None:
            return
        if delta > 0 and current >= self.max_fader:
            # Already at or above the maximum (set on the front panel): never
            # let "volume up" lower the level.
            return
        target = max(0, min(FADER_MAX, current + delta))
        if target != current:
            await self.async_set_fader(target, current)

    async def async_send_raw(self, command: str) -> list[str]:
        """Send a raw command for the ``send_command`` action; errors are raised."""
        if self._wrong_device:
            raise Cp750ConnectionError("A different CP750 answers at this address")
        lines = await self.client.send_raw(command)
        await self.async_request_refresh()
        return lines

    async def async_send_fader_command(self, key: str, value: int) -> list[str]:
        """Run a fader command of the ``send_command`` action through the fader protection.

        The main fader and ``fader_delta`` keep to the maximum and the ramp, like
        the fader entity; a fader preset is capped at the maximum. Returns the
        reply line with the value the unit reports. Errors are raised.
        """
        if self._wrong_device:
            raise Cp750ConnectionError("A different CP750 answers at this address")
        if key == KEY_FADER_DELTA:
            await self.async_step_fader(value)
            key = KEY_FADER
        elif key == KEY_FADER:
            await self.async_set_fader(value)
        else:
            await self.client.set(key, max(0, min(value, self.max_fader)))
        reported = await self.client.query(key)
        await self.async_request_refresh()
        return [f"{key} {reported}"]


def _plain(value: Any) -> int | str | None:
    """Turn a decoded SNMP value into a plain int or str (None when missing)."""
    if isinstance(value, NoValue) or value is None:
        return None
    if isinstance(value, TimeTicks):
        return value.value
    if isinstance(value, bytes):
        return as_text(value)
    if isinstance(value, int | str):
        return value
    return str(value)


def _boot_time(uptime: Any, previous: datetime | None) -> datetime | None:
    """Derive the time of the last restart from sysUpTime, without jitter."""
    if not isinstance(uptime, TimeTicks):
        return previous
    boot = (dt_util.utcnow() - timedelta(seconds=uptime.value / 100)).replace(microsecond=0)
    if previous is not None and abs((boot - previous).total_seconds()) < 60:
        return previous
    return boot
