"""Find Dolby CP750 units on Home Assistant's own network.

A CP750 has a fixed IP address and announces itself nowhere: it has no mDNS,
Bonjour or SSDP, and DHCP is off by default. So Home Assistant cannot discover
it. This search runs only when the user opens "Add integration".

Each address of Home Assistant's own private network gets one connection
attempt on the CP750 control port, with a short timeout. Where something
accepts it, it is asked for its firmware version and serial number, the same
questions the config flow asks, and the session ends with "exit". A CP750
takes 20 control sessions, so these short ones do not get in the way of the
cinema server or the setup software.

This module has no Home Assistant dependency.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
import ipaddress
import logging
from typing import Final

from .api import ConnectionFactory, Cp750Client, Cp750Error, Cp750Identity, async_identify_unit
from .const import DEFAULT_PORT

_LOGGER = logging.getLogger(__name__)

#: Most addresses to search: a /23 network, or the /24 of a bigger one.
MAX_TARGETS: Final = 512
#: Addresses tried at the same time.
CONCURRENCY: Final = 64
#: Longest wait for a connection, and for an answer once connected. A unit on
#: the local network answers in milliseconds; an empty address times out.
SEARCH_CONNECT_TIMEOUT: Final = 0.8
SEARCH_RESPONSE_TIMEOUT: Final = 1.5


@dataclass(frozen=True, slots=True)
class FoundUnit:
    """A CP750 the search found."""

    identity: Cp750Identity
    line_ending: str


def search_targets(interfaces: Iterable[str]) -> list[str]:
    """Return the addresses to search, given Home Assistant's own ("address/prefix").

    Only private IPv4 networks count, so the search never leaves the local
    network. Of a network with more than ``MAX_TARGETS`` addresses, only the
    part (/24) that Home Assistant itself is in is searched.
    """
    own: set[str] = set()
    targets: dict[str, None] = {}  # a dict keeps the order and drops duplicates
    for text in interfaces:
        try:
            interface = ipaddress.IPv4Interface(text)
        except ValueError:
            continue
        network = interface.network
        if not network.is_private or network.is_loopback or network.is_link_local:
            continue
        own.add(str(interface.ip))
        if network.num_addresses > MAX_TARGETS:
            network = ipaddress.IPv4Interface(f"{interface.ip}/24").network
        targets.update(dict.fromkeys(str(host) for host in network.hosts()))
    return [target for target in targets if target not in own][:MAX_TARGETS]


async def async_find_units(
    targets: Iterable[str],
    port: int = DEFAULT_PORT,
    *,
    connection_factory: ConnectionFactory | None = None,
) -> dict[str, FoundUnit]:
    """Return the CP750 units that answer at these addresses, by address."""
    hosts = list(targets)
    slots = asyncio.Semaphore(CONCURRENCY)

    async def _probe(host: str) -> FoundUnit | None:
        def _client(line_ending: str) -> Cp750Client:
            return Cp750Client(
                host,
                port,
                connect_timeout=SEARCH_CONNECT_TIMEOUT,
                response_timeout=SEARCH_RESPONSE_TIMEOUT,
                connection_factory=connection_factory,
                line_ending=line_ending,
            )

        async with slots:
            try:
                identity, line_ending = await async_identify_unit(_client)
            except Cp750Error:
                return None  # expected for almost every address: nothing there
            return FoundUnit(identity=identity, line_ending=line_ending)

    results = await asyncio.gather(*(_probe(host) for host in hosts))
    found = {host: unit for host, unit in zip(hosts, results, strict=True) if unit is not None}
    _LOGGER.debug("Searched %d addresses, found %d CP750 unit(s)", len(hosts), len(found))
    return found
