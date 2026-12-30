"""Tests for the send_command action."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry
import voluptuous as vol

from custom_components.dolby_cp750.const import CONF_MAX_FADER, DOMAIN
from custom_components.dolby_cp750.services import SERVICE_SEND_COMMAND
from homeassistant.auth.models import User
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)

from .conftest import ENTRY_DATA, setup_integration
from .fakes import IP_SETTING, SERIAL, FakeCp750

pytestmark = pytest.mark.usefixtures("fake_agent")


async def _send(
    hass: HomeAssistant,
    entry_id: str,
    command: str,
    context: Context | None = None,
    **extra: Any,
) -> Any:
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_SEND_COMMAND,
        {"config_entry_id": entry_id, "command": command, **extra},
        blocking=True,
        return_response=True,
        context=context,
    )


def _limited_entry(max_fader: float) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Dolby CP750",
        unique_id=SERIAL,
        data=ENTRY_DATA,
        options={CONF_MAX_FADER: max_fader},
    )


def _fader_writes(unit: FakeCp750) -> list[str]:
    """Return the fader values that were set (not the queries)."""
    return [
        line
        for line in unit.received
        if line.startswith("cp750.sys.fader") and not line.endswith("?")
    ]


async def test_send_command(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A command returns the reply lines and the new state is shown."""
    await setup_integration(hass, mock_config_entry)

    response = await _send(hass, mock_config_entry.entry_id, "  cp750.sys.fader 45 ")
    await hass.async_block_till_done()
    assert response == {"lines": ["cp750.sys.fader 45"]}
    assert hass.states.get("number.dolby_cp750_fader").state == "4.5"

    response = await _send(hass, mock_config_entry.entry_id, "status")
    assert "cp750.sys.mute : 0" in response["lines"]


async def test_send_command_invalid(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Commands with characters outside printable ASCII are refused."""
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError):
        await _send(hass, mock_config_entry.entry_id, "fadér ?")


async def test_send_command_unknown_entry(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """An entry ID that is not a CP750 is refused."""
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError):
        await _send(hass, "no-such-entry", "status")


async def test_send_command_entry_not_loaded(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """An unloaded entry is refused."""
    await setup_integration(hass, mock_config_entry)
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await _send(hass, mock_config_entry.entry_id, "status")


async def test_send_command_unit_off(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A unit that is off makes the action fail with an error."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.drop_connections()
    fake_unit.online = False

    with pytest.raises(HomeAssistantError):
        await _send(hass, mock_config_entry.entry_id, "status")


async def test_send_command_wrong_unit(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Commands are not sent to a different unit at the address."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.set_value("cp750.sys.serial_number", "999999")
    fake_unit.drop_connections()
    # The first poll notices the closed connection, the second one the new unit.
    await mock_config_entry.runtime_data.async_refresh()
    await mock_config_entry.runtime_data.async_refresh()

    fake_unit.received.clear()
    with pytest.raises(HomeAssistantError):
        await _send(hass, mock_config_entry.entry_id, "cp750.sys.mute 1")
    assert "cp750.sys.mute 1" not in fake_unit.received


async def test_send_command_admin_only(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    hass_admin_user: User,
) -> None:
    """Only administrators may send raw commands; other users never reach the unit.

    The refused user is an ordinary one who may control every entity, so the
    refusal comes from send_command being an admin action, not from missing
    rights. Automations run without a user and may use it.
    """
    await setup_integration(hass, mock_config_entry)
    operator = await hass.auth.async_create_user("Operator", group_ids=["system-users"])
    assert not operator.is_admin

    # The same user may switch mute through its entity.
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.dolby_cp750_mute"},
        blocking=True,
        context=Context(user_id=operator.id),
    )
    assert fake_unit.value("cp750.sys.mute") == "1"

    fake_unit.received.clear()
    with pytest.raises(Unauthorized):
        await _send(
            hass, mock_config_entry.entry_id, "cp750.sys.mute 0", Context(user_id=operator.id)
        )
    with pytest.raises(UnknownUser):
        await _send(hass, mock_config_entry.entry_id, "cp750.sys.mute 0", Context(user_id="nobody"))
    assert fake_unit.received == []
    assert fake_unit.value("cp750.sys.mute") == "1"

    response = await _send(
        hass, mock_config_entry.entry_id, "cp750.sys.mute 0", Context(user_id=hass_admin_user.id)
    )
    assert response == {"lines": ["cp750.sys.mute 0"]}
    response = await _send(hass, mock_config_entry.entry_id, "cp750.sys.mute ?")
    assert response == {"lines": ["cp750.sys.mute 0"]}


async def test_send_command_fader_is_ramped(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A raw fader command goes up in steps, like the fader entity."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()

    response = await _send(hass, mock_config_entry.entry_id, "cp750.sys.fader 100")
    assert response == {"lines": ["cp750.sys.fader 100"]}
    assert _fader_writes(fake_unit) == [
        "cp750.sys.fader 80",
        "cp750.sys.fader 90",
        "cp750.sys.fader 100",
    ]


async def test_send_command_fader_keeps_to_maximum(
    hass: HomeAssistant, fake_unit: FakeCp750
) -> None:
    """Raw fader, fader_delta and preset commands stop at the maximum from the options."""
    entry = _limited_entry(8.0)
    await setup_integration(hass, entry)
    fake_unit.received.clear()

    response = await _send(hass, entry.entry_id, "CP750.SYS.FADER  100")
    assert response == {"lines": ["cp750.sys.fader 80"]}
    assert fake_unit.value("cp750.sys.fader") == "80"

    response = await _send(hass, entry.entry_id, "cp750.ctrl.fader_delta 15")
    assert response == {"lines": ["cp750.sys.fader 80"]}

    response = await _send(hass, entry.entry_id, "cp750.ctrl.fader_delta -30")
    assert response == {"lines": ["cp750.sys.fader 50"]}

    response = await _send(hass, entry.entry_id, "cp750.sys.fader_preset_1 95")
    assert response == {"lines": ["cp750.sys.fader_preset_1 80"]}
    assert fake_unit.value("cp750.sys.fader_preset_1") == "80"

    assert not any(line.startswith("cp750.ctrl.fader_delta") for line in fake_unit.received)
    assert "cp750.sys.fader 100" not in fake_unit.received


@pytest.mark.parametrize(
    "command",
    [
        "cp750.sys.fader loud",
        "cp750.sys.fader 101",
        "cp750.sys.fader -1",
        "cp750.sys.fader 5 6",
        "cp750.ctrl.fader_delta -101",
        "cp750.sys.fader_preset_m 1000",
    ],
)
async def test_send_command_invalid_fader_value(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry, command: str
) -> None:
    """A fader command needs a number in range; nothing is sent otherwise."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()

    with pytest.raises(ServiceValidationError):
        await _send(hass, mock_config_entry.entry_id, command)
    assert _fader_writes(fake_unit) == []


async def test_send_command_fader_query_is_raw(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Asking for the fader value goes straight to the unit."""
    await setup_integration(hass, mock_config_entry)

    response = await _send(hass, mock_config_entry.entry_id, "cp750.sys.fader ?")
    assert response == {"lines": ["cp750.sys.fader 70"]}


@pytest.mark.parametrize(
    "command",
    [
        "cp750.ctrl.reboot 1",
        "cp750.ctrl.default_params 1",
        "cp750.ctrl.log_erase",
        "CP750.SYS.IP_SETTING 192.0.2.99 255.255.255.0 192.0.2.1 off cp750",
        "cp750.sys.full_ascii_ctrl on",
    ],
)
async def test_send_command_destructive_refused(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry, command: str
) -> None:
    """Commands that reset, restart or re-address the unit need allow_destructive."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()
    parameter = command.split(" ")[0].lower()

    with pytest.raises(ServiceValidationError):
        await _send(hass, mock_config_entry.entry_id, command)
    assert not any(line.lower().startswith(parameter) for line in fake_unit.received)


async def test_send_command_destructive_allowed(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """With allow_destructive the command is sent as-is."""
    await setup_integration(hass, mock_config_entry)

    response = await _send(
        hass, mock_config_entry.entry_id, "cp750.ctrl.reboot 1", allow_destructive=True
    )
    assert response == {"lines": []}
    assert "cp750.ctrl.reboot 1" in fake_unit.received


async def test_send_command_destructive_query_allowed(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Asking for the value of a destructive parameter is always allowed."""
    await setup_integration(hass, mock_config_entry)

    response = await _send(hass, mock_config_entry.entry_id, "cp750.sys.ip_setting ?")
    assert response == {"lines": [f"cp750.sys.ip_setting {IP_SETTING}"]}


async def test_send_command_too_long(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A command is at most 256 characters."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()

    with pytest.raises(vol.Invalid):
        await _send(hass, mock_config_entry.entry_id, "cp750.sys.mute ?" + " " * 250)
    assert fake_unit.received == []
