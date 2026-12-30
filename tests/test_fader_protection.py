"""Tests for the fader level sensor, fader protection and the extra settings."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.dolby_cp750.const import (
    CONF_FADER_RAMP,
    CONF_LINE_ENDING,
    CONF_MAX_FADER,
    DOMAIN,
)
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceNotSupported

from .conftest import ENTRY_DATA, setup_integration
from .fakes import SERIAL, FakeCp750, _range

MEDIA_PLAYER = "media_player.dolby_cp750"
FADER = "number.dolby_cp750_fader"
FADER_LEVEL = "sensor.dolby_cp750_fader_level"

pytestmark = pytest.mark.usefixtures("fake_agent")


def _entry(options: dict[str, Any] | None = None, **data: Any) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Dolby CP750",
        unique_id=SERIAL,
        data={**ENTRY_DATA, **data},
        options=options or {},
    )


async def _call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


def _fader_writes(unit: FakeCp750) -> list[str]:
    """Return the fader values that were set (not the queries)."""
    return [
        line
        for line in unit.received
        if line.startswith("cp750.sys.fader ") and not line.endswith("?")
    ]


async def test_fader_level_sensor(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """The fader is shown in dB: 7.0 is 0 dB, 4.0 is -10 dB."""
    await setup_integration(hass, mock_config_entry)
    state = hass.states.get(FADER_LEVEL)
    assert state.state == "0.0"
    assert state.attributes["unit_of_measurement"] == "dB"

    await _call(hass, "number", "set_value", FADER, value=4.0)
    assert hass.states.get(FADER_LEVEL).state == "-10.0"


async def test_large_increase_is_ramped(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Dragging the volume to the top goes up in steps of 1.0."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()

    await _call(hass, "media_player", "volume_set", MEDIA_PLAYER, volume_level=1.0)
    assert fake_unit.received == [
        "cp750.sys.fader ?",
        "cp750.sys.fader 80",
        "cp750.sys.fader 90",
        "cp750.sys.fader 100",
    ]
    assert hass.states.get(FADER).state == "10.0"


async def test_decrease_is_not_delayed(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Lowering the fader goes in one step, however far."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.received.clear()

    await _call(hass, "number", "set_value", FADER, value=1.0)
    assert _fader_writes(fake_unit) == ["cp750.sys.fader 10"]


async def test_ramp_stops_when_the_unit_refuses(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """When the unit does not take a step, the ramp stops there."""
    fake_unit.params["cp750.sys.fader"] = ("70", _range(0, 85))
    await setup_integration(hass, mock_config_entry)

    await _call(hass, "media_player", "volume_set", MEDIA_PLAYER, volume_level=1.0)
    assert "cp750.sys.fader 100" not in fake_unit.received
    assert fake_unit.value("cp750.sys.fader") == "80"


async def test_ramp_stops_when_unit_is_gone(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A unit that stops answering does not get a ramp, and the user is told."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.drop_connections()
    fake_unit.online = False

    with pytest.raises(HomeAssistantError) as raised:
        await mock_config_entry.runtime_data.async_set_fader(100)
    assert raised.value.translation_key == "command_failed"
    assert fake_unit.value("cp750.sys.fader") == "70"


async def test_ramp_skipped_quietly_while_unit_is_off(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """With the unit known to be off, a fader request is skipped without an error."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.drop_connections()
    fake_unit.online = False
    await mock_config_entry.runtime_data.async_refresh()

    await mock_config_entry.runtime_data.async_set_fader(100)
    await mock_config_entry.runtime_data.async_step_fader(5)
    assert fake_unit.value("cp750.sys.fader") == "70"


async def test_newer_request_replaces_ramp(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """A fader request that comes in during a ramp wins."""
    await setup_integration(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data

    await asyncio.gather(coordinator.async_set_fader(100), coordinator.async_set_fader(50))
    await hass.async_block_till_done()
    assert fake_unit.value("cp750.sys.fader") == "50"
    assert "cp750.sys.fader 100" not in fake_unit.received


async def test_ramp_off(hass: HomeAssistant, fake_unit: FakeCp750) -> None:
    """Without ramping the fader jumps straight to the new level."""
    await setup_integration(hass, _entry({CONF_FADER_RAMP: False}))
    fake_unit.received.clear()

    await _call(hass, "media_player", "volume_set", MEDIA_PLAYER, volume_level=1.0)
    assert fake_unit.received == ["cp750.sys.fader 100"]


async def test_maximum_fader_level(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    entity_registry_enabled_by_default: None,
) -> None:
    """Home Assistant never sets the fader above the maximum."""
    await setup_integration(hass, _entry({CONF_MAX_FADER: 8.0}))
    assert hass.states.get(FADER).attributes["max"] == 8.0
    assert hass.states.get("number.dolby_cp750_fader_preset_digital_1").attributes["max"] == 8.0
    assert hass.states.get("number.dolby_cp750_surround_delay").attributes["max"] == 150

    await _call(hass, "media_player", "volume_set", MEDIA_PLAYER, volume_level=1.0)
    assert fake_unit.value("cp750.sys.fader") == "80"

    fake_unit.received.clear()
    await _call(hass, "media_player", "volume_up", MEDIA_PLAYER)
    assert _fader_writes(fake_unit) == []


async def test_volume_up_never_lowers(hass: HomeAssistant, fake_unit: FakeCp750) -> None:
    """Above the maximum (front panel), volume up does nothing and down still works."""
    fake_unit.set_value("cp750.sys.fader", "90")
    await setup_integration(hass, _entry({CONF_MAX_FADER: 8.0}))

    await _call(hass, "media_player", "volume_up", MEDIA_PLAYER)
    assert fake_unit.value("cp750.sys.fader") == "90"

    await _call(hass, "media_player", "volume_down", MEDIA_PLAYER)
    assert fake_unit.value("cp750.sys.fader") == "80"


async def test_entry_from_version_1_0(hass: HomeAssistant, fake_unit: FakeCp750) -> None:
    """Entries without a stored line ending keep working with LF."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Dolby CP750",
        unique_id=SERIAL,
        data={key: value for key, value in ENTRY_DATA.items() if key != CONF_LINE_ENDING},
    )
    await setup_integration(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(MEDIA_PLAYER).state == STATE_ON


async def test_stored_line_ending_is_used(hass: HomeAssistant, fake_unit: FakeCp750) -> None:
    """A unit that only takes CR works with the line ending found during setup."""
    fake_unit.command_end = b"\r"
    await setup_integration(hass, _entry(line_ending="cr"))

    assert hass.states.get(MEDIA_PLAYER).state == STATE_ON
    assert hass.states.get(FADER).state == "7.0"


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_extra_settings(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry
) -> None:
    """Processing modes, dialnorm, surround boost and subwoofer filter."""
    await setup_integration(hass, mock_config_entry)

    mode = "select.dolby_cp750_processing_mode_digital_1"
    assert hass.states.get(mode).state == "minimum_latency"
    await _call(hass, "select", "select_option", mode, option="silent_switch")
    assert fake_unit.value("cp750.sys.process_mode_1") == "silent_switch"

    pcm_mode = "select.dolby_cp750_pcm_processing_mode"
    await _call(hass, "select", "select_option", pcm_mode, option="mute")
    assert fake_unit.value("cp750.sys.pcm_process_mode") == "mute"

    dialnorm = "switch.dolby_cp750_dialnorm_digital_1"
    assert hass.states.get(dialnorm).state == STATE_ON
    await _call(hass, "switch", "turn_off", dialnorm)
    assert fake_unit.value("cp750.sys.dolby_digital_dialnorm_1") == "off"
    assert hass.states.get(dialnorm).state == STATE_OFF
    await _call(hass, "switch", "turn_on", dialnorm)
    assert fake_unit.value("cp750.sys.dolby_digital_dialnorm_1") == "on"

    boost = "switch.dolby_cp750_surround_boost_analog"
    await _call(hass, "switch", "turn_on", boost)
    assert fake_unit.value("cp750.sys.surround_boost_a") == "1"

    subwoofer = "number.dolby_cp750_subwoofer_filter"
    assert hass.states.get(subwoofer).state == "80"
    await _call(hass, "number", "set_value", subwoofer, value=60)
    assert fake_unit.value("cp750.sys.subwoofer_filter") == "60"


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_dialnorm_without_dolby_digital(hass: HomeAssistant, fake_unit: FakeCp750) -> None:
    """Dialnorm reports n_a without a Dolby Digital signal; the switch is unavailable then."""
    fake_unit.set_value("cp750.sys.dolby_digital_dialnorm_2", "n_a")
    await setup_integration(hass, _entry())

    assert hass.states.get("switch.dolby_cp750_dialnorm_digital_2").state == STATE_UNAVAILABLE


UNUSABLE_FADER_VALUES = ["-50", "250", "loud", "9" * 5000]


@pytest.mark.parametrize("reported", UNUSABLE_FADER_VALUES)
async def test_unusable_fader_value_from_unit(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry, reported: str
) -> None:
    """A fader value outside 0-100 is not shown, and the fader controls are switched off.

    The Fader number is unavailable, the dB sensor unknown and the media player
    offers no volume controls, so Home Assistant refuses them before anything
    reaches the unit. A fader command of send_command reads the fader fresh and
    refuses too: an unusable value is never used as the start of a ramp.
    """
    await setup_integration(hass, mock_config_entry)
    fake_unit.params["cp750.sys.fader"] = (reported, _range(0, 100))
    await mock_config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(FADER).state == STATE_UNAVAILABLE
    assert hass.states.get(FADER_LEVEL).state == "unknown"
    player = hass.states.get(MEDIA_PLAYER)
    assert player.state == STATE_ON
    assert "volume_level" not in player.attributes
    features = MediaPlayerEntityFeature(player.attributes[ATTR_SUPPORTED_FEATURES])
    assert not features & (
        MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.VOLUME_STEP
    )
    # Mute and input are known, so those controls stay.
    assert features & MediaPlayerEntityFeature.VOLUME_MUTE
    assert features & MediaPlayerEntityFeature.SELECT_SOURCE

    fake_unit.received.clear()
    for service, data in (("volume_set", {"volume_level": 0.9}), ("volume_up", {})):
        with pytest.raises(ServiceNotSupported):
            await _call(hass, "media_player", service, MEDIA_PLAYER, **data)
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            DOMAIN,
            "send_command",
            {
                "config_entry_id": mock_config_entry.entry_id,
                "command": "cp750.ctrl.fader_delta 5",
            },
            blocking=True,
            return_response=True,
        )
    assert raised.value.translation_key == "fader_unknown"
    assert _fader_writes(fake_unit) == []


@pytest.mark.parametrize("reported", UNUSABLE_FADER_VALUES)
async def test_fader_is_read_fresh_before_a_ramp(
    hass: HomeAssistant, fake_unit: FakeCp750, mock_config_entry: MockConfigEntry, reported: str
) -> None:
    """A ramp starts from the fader the unit reports now, not from the last poll.

    The last poll showed a normal fader, but the unit now reports a value that
    cannot be used: the command is refused and the fader is not moved.
    """
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(FADER).state == "7.0"
    fake_unit.params["cp750.sys.fader"] = (reported, _range(0, 100))

    fake_unit.received.clear()
    for service, data in (("volume_set", {"volume_level": 0.9}), ("volume_up", {})):
        with pytest.raises(HomeAssistantError) as raised:
            await _call(hass, "media_player", service, MEDIA_PLAYER, **data)
        assert raised.value.translation_key == "fader_unknown"
    assert _fader_writes(fake_unit) == []
