"""Tests for finding a CP750 when the user opens "Add integration"."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.dolby_cp750 import config_flow, search
from custom_components.dolby_cp750.api import Cp750Identity
from custom_components.dolby_cp750.const import (
    CONF_SNMP_ENABLED,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DOMAIN,
)
from custom_components.dolby_cp750.search import (
    MAX_TARGETS,
    FoundUnit,
    async_find_units,
    search_targets,
)
from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import SelectSelector

from .conftest import ENTRY_DATA, HOST
from .fakes import SERIAL, VERSION, FakeCp750

pytestmark = pytest.mark.usefixtures("mock_setup_entry")

OTHER_HOST = "192.0.2.20"
OTHER_SERIAL = "654321"
_ADAPTERS = "homeassistant.components.network.async_get_adapters"

USER_INPUT: dict[str, Any] = {
    CONF_HOST: HOST,
    CONF_PORT: DEFAULT_PORT,
    CONF_SNMP_ENABLED: False,
}


@pytest.fixture(autouse=True)
def own_network() -> Any:
    """Give Home Assistant the documentation network, whatever runs the tests."""
    adapters = [{"enabled": True, "ipv4": [{"address": "192.0.2.1", "network_prefix": 24}]}]
    with patch(_ADAPTERS, AsyncMock(return_value=adapters)):
        yield


def _found(serial: str | None = SERIAL, version: str = VERSION) -> FoundUnit:
    return FoundUnit(identity=Cp750Identity(version=version, serial=serial), line_ending="lf")


async def _open(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    return result


def _choices(result: ConfigFlowResult) -> dict[str, str]:
    """Return the label per address in the list, or nothing if there is no list."""
    field = result["data_schema"].schema[CONF_HOST]
    if not isinstance(field, SelectSelector):
        assert field is str
        return {}
    return {option["value"]: option["label"] for option in field.config["options"]}


def _suggested(result: ConfigFlowResult) -> dict[str, Any]:
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


# --- Where to search ---------------------------------------------------------


def test_search_targets_are_the_own_network() -> None:
    """Every other address of Home Assistant's own network, without duplicates."""
    targets = search_targets(["192.168.7.1/29", "192.168.7.2/29", "not an address"])
    assert targets == [f"192.168.7.{i}" for i in range(3, 7)]


@pytest.mark.parametrize("interface", ["8.8.8.8/24", "127.0.0.1/8", "169.254.10.1/16"])
def test_search_never_leaves_the_private_network(interface: str) -> None:
    """Public, loopback and link-local networks are never searched."""
    assert search_targets([interface]) == []


def test_search_is_limited() -> None:
    """Of a big network only the /24 that Home Assistant is in is searched."""
    targets = search_targets(["10.20.30.40/8"])
    assert len(targets) == 253
    assert targets[0] == "10.20.30.1"
    assert targets[-1] == "10.20.30.254"
    assert len(search_targets(["10.20.30.40/23"])) == MAX_TARGETS - 3


# --- Asking the addresses ------------------------------------------------------


async def test_find_units_asks_every_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """Units answer, empty addresses and other devices are left out."""
    monkeypatch.setattr(search, "SEARCH_RESPONSE_TIMEOUT", 0.05)
    unit = FakeCp750()
    silent = FakeCp750()
    silent.hang = True  # accepts the connection, never answers like a CP750
    asked: list[str] = []

    async def _open_connection(host: str, port: int) -> Any:
        asked.append(host)
        assert port == DEFAULT_PORT
        if host == HOST:
            return await unit.open_connection(host, port)
        if host == OTHER_HOST:
            return await silent.open_connection(host, port)
        raise ConnectionRefusedError("nothing here")

    targets = [HOST, OTHER_HOST, "192.0.2.30"]
    found = await async_find_units(targets, connection_factory=_open_connection)

    assert found == {HOST: _found()}
    assert set(asked) == set(targets)
    # The unit got its questions and the session ended with exit.
    assert unit.received[-1] == "exit"
    assert all(writer.is_closing() for writer in unit.writers)


async def test_find_units_on_slow_networks_stays_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """An address that never answers the connection does not hold the search up."""
    monkeypatch.setattr(search, "SEARCH_CONNECT_TIMEOUT", 0.05)

    async def _never(host: str, port: int) -> Any:
        await asyncio.sleep(10)

    async with asyncio.timeout(2):
        assert await async_find_units(["192.0.2.40", "192.0.2.41"], connection_factory=_never) == {}


# --- The "Add integration" window ----------------------------------------------


async def test_found_unit_is_added_with_one_click(
    hass: HomeAssistant, fake_unit: FakeCp750, fake_agent: Any, found_units: AsyncMock
) -> None:
    """The unit is in the list with its firmware and already filled in."""
    found_units.return_value = {HOST: _found()}
    result = await _open(hass)
    assert _choices(result) == {HOST: f"Dolby CP750 {VERSION} - {HOST}"}
    assert _suggested(result) == {CONF_HOST: HOST}
    assert result["description_placeholders"] == {"found": "1", "default_host": DEFAULT_HOST}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PORT: DEFAULT_PORT, CONF_SNMP_ENABLED: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == HOST
    assert result["result"].unique_id == SERIAL

    # The next time it is no longer looked for at that address.
    found_units.reset_mock()
    found_units.return_value = {}
    await _open(hass)
    assert HOST not in found_units.await_args.args[0]


async def test_nothing_found_suggests_the_factory_address(
    hass: HomeAssistant, found_units: AsyncMock
) -> None:
    """Without a unit on the network the address is free text, with Dolby's default."""
    result = await _open(hass)
    assert _choices(result) == {}
    assert _suggested(result) == {CONF_HOST: DEFAULT_HOST}
    assert result["description_placeholders"] == {"found": "0", "default_host": DEFAULT_HOST}


async def test_another_address_can_be_typed(
    hass: HomeAssistant, fake_unit: FakeCp750, found_units: AsyncMock
) -> None:
    """With a list shown, an address that is not in it can still be typed."""
    found_units.return_value = {OTHER_HOST: _found(OTHER_SERIAL)}
    result = await _open(hass)
    assert OTHER_HOST in _choices(result)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == HOST


async def test_typing_error_keeps_the_typed_address(
    hass: HomeAssistant, found_units: AsyncMock
) -> None:
    """A form that comes back with an error shows what was typed, not a suggestion."""
    found_units.return_value = {OTHER_HOST: _found(OTHER_SERIAL)}
    result = await _open(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_HOST: "http://cp750"}
    )
    assert result["errors"] == {CONF_HOST: "invalid_host"}
    assert _suggested(result)[CONF_HOST] == "http://cp750"


async def test_configured_unit_is_not_contacted_or_listed(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, found_units: AsyncMock
) -> None:
    """A unit that is set up is left out before the search, and by serial number."""
    mock_config_entry.add_to_hass(hass)
    # The same unit answering at a second address is recognised by its serial.
    found_units.return_value = {OTHER_HOST: _found(SERIAL)}

    result = await _open(hass)

    targets = found_units.await_args.args[0]
    assert HOST not in targets
    assert "192.0.2.1" not in targets  # Home Assistant itself
    assert len(targets) == 252
    assert _choices(result) == {}


async def test_ignored_unit_can_still_be_found(hass: HomeAssistant, found_units: AsyncMock) -> None:
    """A unit the user ignored before can still be found and added."""
    MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, unique_id=SERIAL, data={CONF_HOST: HOST}
    ).add_to_hass(hass)
    found_units.return_value = {HOST: _found(SERIAL)}

    assert HOST in _choices(await _open(hass))
    assert HOST in found_units.await_args.args[0]


async def test_search_uses_home_assistants_enabled_networks(
    hass: HomeAssistant, found_units: AsyncMock
) -> None:
    """The networks come from Home Assistant's settings; switched-off ones are skipped."""
    adapters = [
        {"enabled": True, "ipv4": [{"address": "192.168.7.1", "network_prefix": 29}]},
        {"enabled": False, "ipv4": [{"address": "10.0.0.1", "network_prefix": 24}]},
    ]
    with patch(_ADAPTERS, AsyncMock(return_value=adapters)):
        await _open(hass)
    assert found_units.await_args.args[0] == [f"192.168.7.{i}" for i in range(2, 7)]


async def test_failing_search_does_not_block_adding(
    hass: HomeAssistant, found_units: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """Whatever goes wrong with the search, the unit can be added by its address."""
    found_units.side_effect = RuntimeError("broken network stack")
    result = await _open(hass)
    assert _choices(result) == {}
    assert "The search for CP750 units failed" in caplog.text


async def test_slow_search_does_not_block_adding(
    hass: HomeAssistant, found_units: AsyncMock
) -> None:
    """A search that takes too long is given up, and the form comes up anyway."""

    async def _slow(targets: list[str]) -> dict[str, FoundUnit]:
        await asyncio.sleep(10)
        return {}

    found_units.side_effect = _slow
    with patch.object(config_flow, "SEARCH_TIMEOUT", 0.05):
        result = await _open(hass)
    assert _choices(result) == {}
    assert _suggested(result)[CONF_HOST] == DEFAULT_HOST


async def test_reconfigure_does_not_search(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, found_units: AsyncMock
) -> None:
    """Reconfigure keeps the plain address field and never searches."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    assert result["data_schema"].schema[CONF_HOST] is str
    assert _suggested(result)[CONF_HOST] == ENTRY_DATA[CONF_HOST]
    found_units.assert_not_awaited()
