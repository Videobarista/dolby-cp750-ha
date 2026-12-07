"""Seeded fuzz tests for the code that reads data from the network.

The reply parser, the line reader and the SNMP decoder get thousands of random
and mutated inputs. Whatever a CP750, or something pretending to be one, sends
must end in a parsed value or in the integration's own error, never in an
unexpected exception, a hang or unbounded memory use.

The seed is fixed, so every run tests the same inputs, a failure can be
reproduced, and the whole file takes a few seconds. Nothing runs continuously.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import random
from typing import Any

import pytest

from custom_components.dolby_cp750 import api, snmp
from custom_components.dolby_cp750.api import Cp750Client, Cp750Error, parse_line

SEED = 750
ROUNDS = 3000

REPLY_SAMPLES = (
    b"cp750.sys.fader 70\r\n",
    b"cp750.sys.fader : 70\n",
    b"CP750.SYS.INPUT_MODE dig_2\x00\r\n\r\n",
    b"cp750.sys.serial_number 123456\r",
)


def _printable(text: str) -> bool:
    return all(" " <= char <= "~" for char in text)


def _mutate(rng: random.Random, data: bytes) -> bytes:
    """Flip, cut, insert or repeat a few bytes."""
    buffer = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        action = rng.randrange(4)
        position = rng.randrange(len(buffer) + 1)
        if action == 0 and buffer:
            buffer[min(position, len(buffer) - 1)] = rng.randrange(256)
        elif action == 1:
            del buffer[position:]
        elif action == 2:
            buffer[position:position] = rng.randbytes(rng.randint(1, 16))
        else:
            buffer[position:position] = buffer[position : position + rng.randint(1, 32)]
    return bytes(buffer)


def _input(rng: random.Random, samples: tuple[bytes, ...], max_random: int) -> bytes:
    """Return a mutated sample most of the time, otherwise random bytes."""
    if rng.random() < 0.7:
        return _mutate(rng, rng.choice(samples))
    return rng.randbytes(rng.randint(0, max_random))


def test_fuzz_parse_line() -> None:
    """Every reply line parses to printable text or to nothing."""
    rng = random.Random(SEED)
    parsed_count = 0
    for _ in range(ROUNDS):
        parsed = parse_line(_input(rng, REPLY_SAMPLES, 300))
        if parsed is None:
            continue
        parsed_count += 1
        key, value = parsed
        assert key
        assert key == key.lower()
        assert _printable(key)
        assert _printable(value)
    assert parsed_count > ROUNDS // 10


class _StreamWriter:
    """Writer that accepts everything; the replies are already in the reader."""

    def __init__(self) -> None:
        self._closing = False

    def write(self, data: bytes) -> None:
        return None

    async def drain(self) -> None:
        return None

    def is_closing(self) -> bool:
        return self._closing

    def close(self) -> None:
        self._closing = True

    async def wait_closed(self) -> None:
        return None


def _unit_sending(data: bytes, *, eof: bool) -> Callable[[str, int], Any]:
    """Return a connection factory for a unit that sends ``data`` whatever it is asked."""

    async def _open(host: str, port: int) -> tuple[asyncio.StreamReader, _StreamWriter]:
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        if eof:
            reader.feed_eof()
        return reader, _StreamWriter()

    return _open


def _client(factory: Callable[[str, int], Any]) -> Cp750Client:
    return Cp750Client(
        "192.0.2.10",
        connect_timeout=0.1,
        response_timeout=0.01,
        connection_factory=factory,  # type: ignore[arg-type]
    )


async def test_fuzz_query() -> None:
    """A query on a random byte stream gives a printable value or a Cp750Error."""
    rng = random.Random(SEED)
    for _ in range(400):
        chunks = [_input(rng, REPLY_SAMPLES, 200) for _ in range(rng.randint(1, 6))]
        client = _client(_unit_sending(b"".join(chunks), eof=rng.random() < 0.8))
        try:
            value = await client.query("cp750.sys.fader")
        except Cp750Error:
            pass
        else:
            assert _printable(value)
        await client.disconnect()


async def test_fuzz_send_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raw replies stay printable and within the size limits."""
    monkeypatch.setattr(api, "RAW_IDLE_TIMEOUT", 0.01)
    rng = random.Random(SEED)
    for _ in range(200):
        chunks = [_input(rng, REPLY_SAMPLES, 4000) for _ in range(rng.randint(1, 40))]
        client = _client(_unit_sending(b"".join(chunks), eof=True))
        try:
            lines = await client.send_raw("status")
        except Cp750Error:
            lines = []
        finally:
            await client.disconnect()
        assert len(lines) <= api.RAW_MAX_LINES
        assert sum(len(line) for line in lines) <= api.RAW_MAX_BYTES
        assert all(line and _printable(line) for line in lines)


def _snmp_response(rng: random.Random) -> bytes:
    """Return a valid SNMP response with random values of every supported type."""
    values: list[Any] = [
        rng.randint(-(2**31), 2**31 - 1),
        rng.randbytes(rng.randint(0, 40)),
        None,
        snmp.TimeTicks(rng.randint(0, 2**32 - 1)),
        snmp.NoValue.NO_SUCH_OBJECT,
        snmp.NoValue.END_OF_MIB_VIEW,
    ]
    varbinds = [
        (f"1.3.6.1.4.1.6729.2.1.1.1.2.2.{rng.randint(1, 11)}.0", rng.choice(values))
        for _ in range(rng.randint(1, 8))
    ]
    return snmp.encode_message(
        version=rng.choice((snmp.SNMP_V1, snmp.SNMP_V2C)),
        community="public",
        pdu_type=snmp.PDU_RESPONSE,
        request_id=rng.randint(1, 2**31 - 1),
        varbinds=varbinds,
    )


def test_fuzz_snmp_decoder() -> None:
    """Every datagram decodes to values within the SNMP ranges or raises SnmpError."""
    rng = random.Random(SEED)
    decoded = 0
    for _ in range(ROUNDS):
        if rng.random() < 0.8:
            data = _mutate(rng, _snmp_response(rng))
        else:
            data = rng.randbytes(rng.randint(0, 400))
        try:
            message = snmp.decode_message(data)
        except snmp.SnmpError:
            continue
        decoded += 1
        assert -(2**31) <= message.request_id <= 2**31 - 1
        for oid, value in message.varbinds:
            assert all(arc.isdigit() for arc in oid.split("."))
            if isinstance(value, snmp.TimeTicks):
                assert 0 <= value.value <= 2**32 - 1
            elif isinstance(value, int):
                assert -(2**31) <= value <= 2**64 - 1
    # Enough inputs survive the mutations to exercise the value decoders too.
    assert decoded > 50


async def test_fuzz_snmp_client() -> None:
    """Random datagrams are dropped by the client without any other exception."""
    rng = random.Random(SEED)
    unexpected: list[Exception] = []
    for _ in range(300):
        reply = _input(rng, (_snmp_response(rng),), 300)

        def _script(protocol: Any, data: bytes, reply: bytes = reply) -> None:
            # The event loop would only log an exception raised here, so collect it.
            try:
                protocol.datagram_received(reply, ("192.0.2.10", 161))
            except Exception as err:
                unexpected.append(err)

        async def _factory(
            loop: asyncio.AbstractEventLoop, factory: Any, host: str, port: int
        ) -> Any:
            return _Transport(loop, factory(), _script)

        client = snmp.SnmpClient(
            "192.0.2.10", "public", timeout=0.005, retries=0, endpoint_factory=_factory
        )
        with pytest.raises(snmp.SnmpError):
            await client.get(["1.3.6.1.4.1.6729.2.1.1.1.2.2.6.0"])
    assert unexpected == []


class _Transport:
    """Datagram transport that answers every request through a script."""

    def __init__(self, loop: asyncio.AbstractEventLoop, protocol: Any, script: Any) -> None:
        self._loop = loop
        self._protocol = protocol
        self._script = script

    def sendto(self, data: bytes) -> None:
        self._loop.call_soon(self._script, self._protocol, data)

    def close(self) -> None:
        return None
