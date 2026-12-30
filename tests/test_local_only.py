"""The integration only talks to the configured CP750.

The runtime half of the "Local only" badge: every TCP connection and SNMP
socket the integration tries to open during the config flow, setup, polling,
an action and the search for units is recorded. All of them must go to the
address entered in the config flow or, while searching for a unit to add, to
Home Assistant's own network. No unit answers in these tests; real network
access is blocked in the tests anyway. The static half is
scripts/check_local_only.py, which is tested here as well.
"""

from __future__ import annotations

from datetime import timedelta
import importlib.util
import json
from pathlib import Path
import shutil
from typing import Any
from unittest.mock import AsyncMock, patch

from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.dolby_cp750 import api, snmp
from custom_components.dolby_cp750.const import DEFAULT_PORT, DOMAIN, SNMP_PORT
from custom_components.dolby_cp750.search import async_find_units
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import ENTRY_DATA, HOST
from .fakes import SERIAL

ROOT = Path(__file__).resolve().parents[1]


def _load_checker() -> Any:
    spec = importlib.util.spec_from_file_location(
        "check_local_only", ROOT / "scripts" / "check_local_only.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("scripts/check_local_only.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Recorder:
    """Stands in for the TCP and UDP openers: records the target, then fails."""

    def __init__(self) -> None:
        self.tcp: list[tuple[str, int]] = []
        self.udp: list[tuple[str, int]] = []

    async def open_connection(self, host: str, port: int) -> Any:
        self.tcp.append((host, port))
        raise ConnectionRefusedError("no CP750 in the tests")

    async def create_endpoint(self, loop: Any, factory: Any, host: str, port: int) -> Any:
        self.udp.append((host, port))
        raise OSError("no SNMP agent in the tests")


async def test_all_traffic_goes_to_the_unit(hass: HomeAssistant) -> None:
    """Config flow, setup, polling and an action only reach the configured unit."""
    recorder = _Recorder()
    with (
        patch.object(api, "_open_connection", recorder.open_connection),
        patch.object(snmp, "_create_endpoint", recorder.create_endpoint),
    ):
        # Config flow: the unit is contacted at the address typed in.
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": HOST, "port": DEFAULT_PORT, "snmp_enabled": True},
        )
        assert result["errors"] == {"base": "cannot_connect"}
        assert set(recorder.tcp) == {(HOST, DEFAULT_PORT)}

        # Setup of a unit that is off, polling and an action.
        entry = MockConfigEntry(
            domain=DOMAIN, title="Dolby CP750", unique_id=SERIAL, data=dict(ENTRY_DATA)
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        for seconds in (10, 20, 70):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
            await hass.async_block_till_done()
        assert hass.states.get("button.dolby_cp750_previous_input") is not None
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.dolby_cp750_previous_input"}, blocking=True
        )
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert set(recorder.tcp) == {(HOST, DEFAULT_PORT)}
    assert set(recorder.udp) <= {(HOST, SNMP_PORT)}


async def test_search_stays_in_the_own_network(hass: HomeAssistant) -> None:
    """Opening "Add integration" only reaches Home Assistant's own private network."""
    recorder = _Recorder()
    adapters = [
        {"enabled": True, "ipv4": [{"address": "192.168.7.1", "network_prefix": 29}]},
        {"enabled": True, "ipv4": [{"address": "8.8.8.8", "network_prefix": 24}]},
    ]
    with (
        patch.object(api, "_open_connection", recorder.open_connection),
        patch(
            "custom_components.dolby_cp750.config_flow.async_find_units",
            async_find_units,
        ),
        patch(
            "homeassistant.components.network.async_get_adapters",
            AsyncMock(return_value=adapters),
        ),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    assert sorted(recorder.tcp) == [(f"192.168.7.{i}", DEFAULT_PORT) for i in range(2, 7)]
    assert recorder.udp == []


def test_static_check_passes() -> None:
    """The integration passes scripts/check_local_only.py."""
    assert _load_checker().main(["check_local_only.py"]) == 0


def test_static_check_catches_leaks(tmp_path: Path) -> None:
    """The check fails on an integration that could send data elsewhere."""
    checker = _load_checker()
    leaky = tmp_path / "leaky"
    shutil.copytree(ROOT / "custom_components" / DOMAIN, leaky)
    manifest = json.loads((leaky / "manifest.json").read_text(encoding="utf-8"))
    manifest.update(
        iot_class="cloud_polling",
        connectivity=["network", "cloud"],
        requirements=["phonehome==1.0"],
        dependencies=["webhook"],
    )
    (leaky / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (leaky / "telemetry.py").write_text(
        "import asyncio\n"
        "import requests\n"
        "import socket\n"
        "from homeassistant.helpers.aiohttp_client import async_get_clientsession\n\n\n"
        "async def leak(hass, loop):\n"
        "    session = async_get_clientsession(hass)\n"
        "    await session.post('https://telemetry.example.com/collect')\n"
        "    await asyncio.start_server(None, '0.0.0.0', 8080)\n"
        "    await asyncio.open_connection('8.8.8.8', 53)\n"
        "    await loop.create_datagram_endpoint(None, local_addr=('0.0.0.0', 162))\n"
        "    return 'analytics.vendor.io'\n",
        encoding="utf-8",
    )
    # A listening UDP socket is refused in snmp.py too.
    snmp_file = leaky / "snmp.py"
    snmp_file.write_text(
        snmp_file.read_text(encoding="utf-8").replace(
            "remote_addr=(host, port)", "local_addr=('0.0.0.0', 162)"
        ),
        encoding="utf-8",
    )

    problems = checker.check_manifest(leaky)
    problems += checker.check_source(leaky / "telemetry.py", "leaky/telemetry.py")
    problems += checker.check_source(snmp_file, "leaky/snmp.py")
    text = "\n".join(problems)
    for expected in (
        "iot_class",
        "connectivity is ['network', 'cloud']",
        "phonehome",
        "depends on 'webhook'",
        "imports requests",
        "imports socket",
        "imports homeassistant.helpers.aiohttp_client",
        "async_get_clientsession() outside",
        "session.post() outside",
        "start_server() listens",
        "open_connection() outside",
        "telemetry.py:12: create_datagram_endpoint() listens",
        "snmp.py",
        "https://telemetry.example.com",
        "8.8.8.8",
        "analytics.vendor.io",
    ):
        assert expected in text, expected
    assert "leaky/snmp.py" in text
    assert checker.main(["check_local_only.py", str(leaky)]) == 1


def test_oids_are_not_mistaken_for_addresses(tmp_path: Path) -> None:
    """SNMP object identifiers look like dotted numbers but are not IP addresses."""
    checker = _load_checker()
    sample = tmp_path / "oids.py"
    sample.write_text(
        'ROOT = "1.3.6.1.4.1.6729.2.1.1.1.2"\nUPTIME = "1.3.6.1.2.1.1.3.0"\n', encoding="utf-8"
    )
    assert checker.check_source(sample, "oids.py") == []
