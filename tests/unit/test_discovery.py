"""Verify wake hints are constrained to discovery metadata."""

import asyncio
import socket
import sys
from unittest.mock import Mock

import pytest
import tinytuya

from custom_components.tuya_local_extended.low_power.discovery import (
    Discovery,
    WakeHint,
    decode_hint,
)

_HOST = "192.0.2.10"


def test_decode_encrypted_discovery_discards_fake_measurements() -> None:
    body = b'{"gwId":"fixture_device","ip":"192.0.2.10","productKey":"candidate","dps":{"1":42}}'
    data = tinytuya.encrypt(body, tinytuya.udpkey)
    assert decode_hint(data, _HOST) == WakeHint("fixture_device", _HOST, "candidate")


@pytest.mark.parametrize(
    "packet",
    [
        b"garbage data",
        b'{"gwId":"fixture_device","ip":"192.0.2.20"}',
        b'{"gwId":"fixture_device","from":"app"}',
        b'{"gwId":"fixture/device"}',
        b'{"productKey":"standalone_app"}',
        b'{"gwId":"fixture_device","productKey":5}',
        b"{}" * 3000,
    ],
)
def test_malformed_or_conflicting_discovery_has_no_effect(packet: bytes) -> None:
    assert decode_hint(packet, _HOST) is None


async def test_listeners_bind_broadcast_only_and_keep_partial_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    targets = []
    transports = []
    received = []

    async def endpoint(factory, *, local_addr, **kwargs):
        targets.append((local_addr, kwargs))
        if local_addr[1] == 6667:
            raise OSError
        protocol = factory()
        protocol.datagram_received(b'{"gwId":"fixture_device"}', (_HOST, 6667))
        transport = Mock()
        transports.append(transport)
        return transport, protocol

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "create_datagram_endpoint", endpoint)
    discovery = Discovery(received.append)
    await discovery.async_start()
    await discovery.async_start()
    assert [addr for addr, _ in targets] == [
        ("255.255.255.255", p) for p in (6666, 6667, 7000)
    ]
    assert all(kwargs["reuse_port"] for _, kwargs in targets)
    assert received == [WakeHint("fixture_device", _HOST)] * 2
    discovery.close()
    for transport in transports:
        transport.close.assert_called_once_with()


@pytest.mark.usefixtures("socket_enabled")
def test_limited_broadcast_socket_leaves_unicast_with_wildcard() -> None:
    if sys.platform != "linux" or not hasattr(socket, "SO_REUSEPORT"):
        pytest.skip("Limited-broadcast socket sharing is supported on Linux")
    try:
        wildcard = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except PermissionError:
        pytest.skip("Loopback sockets are disabled in this environment")
    with (
        wildcard,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as limited,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
    ):
        for listener in (wildcard, limited):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            listener.settimeout(0.2)
        wildcard.bind(("", 0))
        port = wildcard.getsockname()[1]
        limited.bind(("255.255.255.255", port))
        sender.bind(("127.0.0.1", 0))
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        sender.sendto(b"unicast", ("127.0.0.1", port))
        assert wildcard.recv(40) == b"unicast"
        with pytest.raises(TimeoutError):
            limited.recv(40)

        sender.sendto(b"broadcast", ("255.255.255.255", port))
        assert wildcard.recv(40) == limited.recv(40) == b"broadcast"
