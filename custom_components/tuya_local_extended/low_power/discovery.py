"""Passive, limited-broadcast wake hints that leave upstream unicast alone."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
import logging
import re
import socket
import sys

import tinytuya

_LOGGER = logging.getLogger(__name__)
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PORTS = (tinytuya.UDPPORT, tinytuya.UDPPORTS, tinytuya.UDPPORTAPP)
_MAX_DATAGRAM = 4048


@dataclass(frozen=True, slots=True)
class WakeHint:
    """An unverified discovery announcement from a possible awake device."""

    device_id: str
    host: str
    product_id: str | None = None


def decode_hint(data: bytes, source: str) -> WakeHint | None:
    """Use the datagram sender as the candidate address and ignore DPS entirely."""
    if not data or len(data) > _MAX_DATAGRAM:
        return None
    try:
        address = IPv4Address(source)
        if address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF:
            return None
        packet = json.loads(
            data if data.startswith(b"{") else tinytuya.decrypt_udp(data)
        )
    except Exception:
        # Third-party UDP and JSON decoding may raise several backend-specific
        # errors. No unauthenticated packet content is logged.
        return None
    if not isinstance(packet, dict) or packet.get("from") == "app":
        return None
    if packet.get("ip", source) != source:
        return None
    identifier = packet.get("gwId")
    if not isinstance(identifier, str) or not _IDENTIFIER.fullmatch(identifier):
        return None
    product_id = packet.get("productKey")
    if product_id is not None and (
        not isinstance(product_id, str) or not _IDENTIFIER.fullmatch(product_id)
    ):
        return None
    return WakeHint(identifier, str(address), product_id)


class _Listener(asyncio.DatagramProtocol):
    def __init__(self, on_hint: Callable[[WakeHint], None]) -> None:
        self._on_hint = on_hint

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if hint := decode_hint(data, addr[0]):
            self._on_hint(hint)


class Discovery:
    """Share one broadcast-only socket per Tuya discovery port."""

    def __init__(self, on_hint: Callable[[WakeHint], None]) -> None:
        self._on_hint = on_hint
        self._transports: list[asyncio.DatagramTransport] = []

    async def async_start(self) -> None:
        """Start receivers on Linux where wildcard and limited broadcast coexist."""
        if self._transports:
            return
        if sys.platform != "linux" or not hasattr(socket, "SO_REUSEPORT"):
            raise OSError("Broadcast-only sharing is unavailable")
        loop = asyncio.get_running_loop()
        try:
            for port in _PORTS:
                try:
                    transport, _ = await loop.create_datagram_endpoint(
                        lambda: _Listener(self._on_hint),
                        local_addr=("255.255.255.255", port),
                        family=socket.AF_INET,
                        reuse_port=True,
                        allow_broadcast=True,
                    )
                except OSError:
                    _LOGGER.debug("Passive Tuya discovery port %s is unavailable", port)
                else:
                    self._transports.append(transport)
            if not self._transports:
                raise OSError("No passive discovery socket could be opened")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Release every broadcast socket."""
        for transport in self._transports:
            transport.close()
        self._transports.clear()
