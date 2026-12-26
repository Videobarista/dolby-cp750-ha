"""Tests for the repair issue and the log lines when the unit comes and goes."""

from __future__ import annotations

import logging

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.dolby_cp750.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .conftest import HOST, setup_integration
from .fakes import SERIAL, FakeCp750, FakeSnmpAgent

pytestmark = pytest.mark.usefixtures("fake_agent")

OTHER_SERIAL = "999999"


def _own_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name.startswith("custom_components.dolby_cp750")
        and record.levelno >= logging.WARNING
    ]


def _issue(issue_registry: ir.IssueRegistry, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return issue_registry.async_get_issue(DOMAIN, f"wrong_device_{entry.entry_id}")


async def test_wrong_unit_at_setup_shows_a_repair(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A different unit at the address is reported in Repairs, until it is fixed."""
    fake_unit.set_value("cp750.sys.serial_number", OTHER_SERIAL)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR

    issue = _issue(issue_registry, mock_config_entry)
    assert issue is not None
    assert issue.translation_key == "wrong_device"
    assert issue.severity is ir.IssueSeverity.ERROR
    assert not issue.is_fixable
    assert issue.translation_placeholders == {"name": "Dolby CP750", "host": HOST}

    # The right unit is back at the address (or the address was corrected).
    fake_unit.set_value("cp750.sys.serial_number", SERIAL)
    assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert _issue(issue_registry, mock_config_entry) is None


async def test_wrong_unit_while_running_shows_a_repair_once(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A unit swapped while running gets one repair issue, gone once the unit is back."""
    await setup_integration(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    assert _issue(issue_registry, mock_config_entry) is None

    fake_unit.set_value("cp750.sys.serial_number", OTHER_SERIAL)
    fake_unit.drop_connections()
    for _ in range(3):
        await coordinator.async_refresh()
    assert _issue(issue_registry, mock_config_entry) is not None
    assert len(issue_registry.issues) == 1

    fake_unit.set_value("cp750.sys.serial_number", SERIAL)
    fake_unit.drop_connections()
    for _ in range(2):
        await coordinator.async_refresh()
    assert _issue(issue_registry, mock_config_entry) is None


async def test_repair_removed_with_the_entry(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Deleting an entry whose setup failed also removes its repair issue."""
    fake_unit.set_value("cp750.sys.serial_number", OTHER_SERIAL)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(issue_registry, mock_config_entry) is not None

    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(issue_registry, mock_config_entry) is None


async def test_repair_removed_on_unload(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Unloading (for example disabling) the entry does not leave the issue behind."""
    await setup_integration(hass, mock_config_entry)
    fake_unit.set_value("cp750.sys.serial_number", OTHER_SERIAL)
    fake_unit.drop_connections()
    # The first poll notices the closed connection, the next one the other unit.
    await mock_config_entry.runtime_data.async_refresh()
    await mock_config_entry.runtime_data.async_refresh()
    assert _issue(issue_registry, mock_config_entry) is not None

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert _issue(issue_registry, mock_config_entry) is None


async def test_unavailable_and_back_logged_once(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Going offline and coming back are each logged once, at info level."""
    await setup_integration(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    caplog.set_level(logging.INFO, logger="custom_components.dolby_cp750")

    fake_unit.online = False
    fake_unit.drop_connections()
    for _ in range(3):
        await coordinator.async_refresh()
    offline = [r for r in caplog.records if "is not responding" in r.getMessage()]
    assert len(offline) == 1
    assert offline[0].levelno == logging.INFO

    fake_unit.online = True
    for _ in range(3):
        await coordinator.async_refresh()
    back = [r for r in caplog.records if "is responding again" in r.getMessage()]
    assert len(back) == 1
    assert back[0].levelno == logging.INFO
    assert not _own_warnings(caplog)


async def test_switched_off_at_start_is_not_a_warning(
    hass: HomeAssistant,
    fake_unit: FakeCp750,
    fake_agent: FakeSnmpAgent,
    mock_config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A unit that is off when Home Assistant starts gives one info line, no warning."""
    fake_unit.online = False
    fake_agent.online = False
    caplog.set_level(logging.INFO, logger="custom_components.dolby_cp750")
    await setup_integration(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert len([r for r in caplog.records if "is not responding" in r.getMessage()]) == 1
    assert not _own_warnings(caplog)
