"""One bounded TinyTuya connection for a read-only local wake window."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from inspect import signature
from ipaddress import IPv4Address
import logging
from os import urandom
import socket
from time import monotonic
from typing import TYPE_CHECKING, Any

import tinytuya

from ..const import DOMAIN, MAX_CONCURRENT_PROBES, PROTOCOLS

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..models import Settings


class Error(StrEnum):
    """Sanitized transport outcomes."""

    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    AUTHENTICATION = "authentication"
    PROTOCOL = "protocol"
    KEY_OR_PROTOCOL = "key_or_protocol"
    NO_DPS = "no_dps"
    TRANSPORT = "transport"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """DPS verified by the selected protocol's available integrity checks."""

    values: dict[str, object] = field(default_factory=dict)
    protocol: str | None = None
    error: Error | None = None
    authenticated: bool = False


_PRIVATE_LOGGER = logging.Logger("tuya_local_extended.tinytuya_connection")
_PRIVATE_LOGGER.disabled = True
_DNS_TASKS_KEY = f"{DOMAIN}_dns_tasks"
TINYTUYA_VERSION = "1.21.2"
_DEVICE_HOOKS = {
    "_get_socket": ("self", "renew"),
    "_recv_all": ("self", "length"),
    "_receive": ("self",),
    "_decode_payload": ("self", "payload"),
    "_encode_message": ("self", "msg"),
    "_negotiate_session_key": ("self",),
    "status": ("self", "nowait"),
    "receive": ("self",),
    "set_dpsUsed": ("self", "dps_to_request"),
    "set_retry": ("self", "retry"),
    "set_sendWait": ("self", "s"),
    "close": ("self",),
}
_STATUS_COMMANDS = frozenset(
    (tinytuya.STATUS, tinytuya.DP_QUERY, tinytuya.DP_QUERY_NEW, tinytuya.UPDATEDPS)
)
_ERRORS = {
    str(tinytuya.ERR_TIMEOUT): Error.TIMEOUT,
    str(tinytuya.ERR_CONNECT): Error.UNREACHABLE,
    str(tinytuya.ERR_OFFLINE): Error.UNREACHABLE,
    str(tinytuya.ERR_KEY_OR_VER): Error.KEY_OR_PROTOCOL,
    str(tinytuya.ERR_PAYLOAD): Error.KEY_OR_PROTOCOL,
    str(tinytuya.ERR_JSON): Error.PROTOCOL,
    str(tinytuya.ERR_DEVTYPE): Error.PROTOCOL,
    str(tinytuya.ERR_FUNCTION): Error.PROTOCOL,
}


def is_supported() -> bool:
    """Check the pinned version and the subclass's TinyTuya runtime contract."""
    if getattr(tinytuya, "__version__", None) != TINYTUYA_VERSION:
        return False
    try:
        device = tinytuya.Device
        return isinstance(device._log, property) and all(
            tuple(signature(getattr(device, name)).parameters) == parameters
            for name, parameters in _DEVICE_HOOKS.items()
        )
    except AttributeError, TypeError, ValueError:
        return False


class _BoundedDevice(tinytuya.Device):
    """Scope TinyTuya frame checks, deadlines and credential logging to this device."""

    def __init__(self, settings: Settings, address: str, deadline: float) -> None:
        self.deadline = deadline
        self.session_verified = False
        self.failure: Error | None = None
        self.opened = False
        self._requested_dps = {
            "1": None,
            **dict.fromkeys(mapping.dp for mapping in settings.mappings),
        }
        super().__init__(
            settings.device_id,
            address=address,
            local_key=settings.local_key,
            version=float(settings.protocol),
            connection_timeout=settings.connection_timeout,
            connection_retry_limit=1,
            send_retry_limit=0,
            persist=True,
        )
        self.set_retry(False)
        self.set_sendWait(None)

    @property
    def _log(self) -> logging.Logger:
        # TinyTuya logs the actual local/session key on selected device paths.
        return _PRIVATE_LOGGER

    def _remaining(self) -> float:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            self.failure = self.failure or Error.TIMEOUT
            raise TimeoutError
        return remaining

    def _get_socket(self, renew: bool) -> bool | int:
        if self.socket is None and self.opened:
            return tinytuya.ERR_CONNECT
        try:
            remaining = self._remaining()
        except TimeoutError:
            return tinytuya.ERR_TIMEOUT
        self.connection_timeout = remaining
        if self.socket is not None:
            self.socket.settimeout(remaining)
        was_open = self.socket is not None
        outcome = super()._get_socket(renew)
        if not was_open and outcome == tinytuya.ERR_OFFLINE and self.failure is None:
            self.failure = Error.TIMEOUT
        self.opened = self.opened or self.socket is not None
        return outcome

    def _recv_all(self, length: int) -> bytes:
        received = bytearray()
        while len(received) < length:
            self.socket.settimeout(self._remaining())
            try:
                chunk = self.socket.recv(length - len(received))
            except TimeoutError:
                self.failure = self.failure or Error.TIMEOUT
                raise
            if not chunk:
                self.failure = self.failure or Error.UNREACHABLE
                raise ConnectionResetError
            received.extend(chunk)
        return bytes(received)

    def _negotiate_session_key(self) -> bool:
        self.session_verified = super()._negotiate_session_key()
        return self.session_verified

    def _receive(self) -> Any:
        # The pinned TinyTuya release rejects invalid GCM tags itself. Its
        # 55AA parser also reports HMAC/CRC failures, which we enforce here.
        try:
            message = super()._receive()
        except tinytuya.DecodeError as exc:
            if "GCM authentication failed" in str(exc):
                self.failure = Error.AUTHENTICATION
            else:
                self.failure = self.failure or Error.KEY_OR_PROTOCOL
            raise
        expected_prefix = (
            tinytuya.PREFIX_6699_VALUE
            if self.version == 3.5
            else tinytuya.PREFIX_55AA_VALUE
        )
        if message.prefix != expected_prefix:
            self.failure = Error.PROTOCOL
            raise tinytuya.DecodeError("Unexpected frame format")
        if not message.crc_good:
            self.failure = (
                Error.AUTHENTICATION if self.version == 3.4 else Error.PROTOCOL
            )
            raise tinytuya.DecodeError("Frame integrity check failed")
        if self.session_verified or self.version == 3.3:
            expected_query_reply = (
                self.dev_type == "device22" and message.cmd == tinytuya.CONTROL_NEW
            )
            if message.cmd not in _STATUS_COMMANDS and not expected_query_reply:
                self.failure = Error.PROTOCOL
                raise tinytuya.DecodeError("Unexpected status response")
            if message.retcode != 0:
                if self.session_verified:
                    # Treat the rejection like an empty ACK. Discard its payload and
                    # let probe read a possible report on the same socket.
                    return message._replace(payload=b"")
                self.failure = Error.PROTOCOL
                raise tinytuya.DecodeError("Status query rejected")
        return message

    def _decode_payload(self, payload: bytes) -> Any:
        if self.version == 3.3 and payload.startswith(b"3.1"):
            self.failure = Error.PROTOCOL
            return None
        decoded = super()._decode_payload(payload)
        if self.dev_type == "device22":
            # TinyTuya retries its read-only query with just DPS 1 by default.
            # Give it the configured IDs as well, all with null query values.
            self.set_dpsUsed(self._requested_dps)
        return decoded

    def _encode_message(self, message: Any) -> bytes:
        if self.version != 3.5:
            return super()._encode_message(message)
        # The framing follows TinyTuya 1.21.2 (Jason Cox, MIT, see
        # LICENSE-tinytuya.txt). TinyTuya uses a fixed GCM nonce when its logger is set
        # to DEBUG. Supplying a nonce to its packer keeps our traffic safe
        # even when upstream is being debugged in the same process.
        payload = message.payload
        if message.cmd not in tinytuya.NO_PROTOCOL_HEADER_CMDS:
            payload = self.version_header + payload
        frame = tinytuya.TuyaMessage(
            self.seqno,
            message.cmd,
            None,
            payload,
            0,
            True,
            tinytuya.PREFIX_6699_VALUE,
            urandom(12),
        )
        self.seqno += 1
        return tinytuya.pack_message(frame, hmac_key=self.local_key)

    def __repr__(self) -> str:
        return "<Tuya Local Extended connection>"


def _unicast_address(host: str) -> str:
    """Only allow unicast IPv4 on the TinyTuya wire path."""
    address = IPv4Address(host)
    if address.is_multicast or address.is_unspecified or int(address) == 0xFFFFFFFF:
        raise OSError
    return str(address)


async def _lookup_host(hass: HomeAssistant, host: str) -> str | None:
    try:
        addresses = await hass.loop.getaddrinfo(
            host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
        )
    except OSError:
        return None
    for _, _, _, _, address in addresses:
        if not isinstance(address[0], str):
            continue
        try:
            return _unicast_address(address[0])
        except OSError, ValueError:
            continue
    return None


async def _resolve_host(hass: HomeAssistant, host: str) -> str:
    """Share pending OS lookups and bound the number that can outlive a probe."""
    tasks: dict[str, asyncio.Task[str | None]] = hass.data.setdefault(
        _DNS_TASKS_KEY, {}
    )
    if host not in tasks:
        if len(tasks) >= MAX_CONCURRENT_PROBES:
            raise TimeoutError
        lookup = hass.loop.create_task(_lookup_host(hass, host))
        tasks[host] = lookup

        def finish(task: asyncio.Task[str | None]) -> None:
            tasks.pop(host, None)
            if not task.cancelled():
                task.exception()  # Observe errors after the last waiter times out.

        lookup.add_done_callback(finish)
    if address := await asyncio.shield(tasks[host]):
        return address
    raise OSError


def _status_result(
    device: _BoundedDevice, settings: Settings, response: object
) -> ProbeResult:
    error = None
    if isinstance(response, dict) and "Err" in response:
        error = device.failure or _ERRORS.get(str(response["Err"]), Error.TRANSPORT)
    elif response is None:
        error = device.failure
    if error is not None:
        if device.session_verified and error in (
            Error.UNREACHABLE,
            Error.TIMEOUT,
        ):
            return ProbeResult(
                protocol=settings.protocol, error=Error.NO_DPS, authenticated=True
            )
        return ProbeResult(error=error)
    if isinstance(response, dict):
        if "invalid_json" in response:
            return ProbeResult(error=Error.PROTOCOL)
        data = response.get("data")
        for report in (response, data):
            if isinstance(report, dict) and (
                report.get("cid") is not None
                or any(
                    report.get(key, settings.device_id) != settings.device_id
                    for key in ("devId", "gwId")
                )
            ):
                return ProbeResult(error=Error.PROTOCOL)
        values = response.get("dps")
        if isinstance(values, dict) and values:
            # Legacy 3.3 DPS require successful local-key decryption, but the
            # wire format has CRC32 where 3.4 and 3.5 provide message authentication.
            if device.session_verified or settings.protocol == "3.3":
                return ProbeResult(dict(values), settings.protocol, authenticated=True)
    if device.session_verified:
        return ProbeResult(
            protocol=settings.protocol, error=Error.NO_DPS, authenticated=True
        )
    return ProbeResult(error=Error.NO_DPS)


def probe(
    settings: Settings, address: str, deadline: float | None = None
) -> ProbeResult:
    """Run a short query to a numeric address and release all sockets."""
    if settings.protocol not in PROTOCOLS:
        return ProbeResult(error=Error.PROTOCOL)
    if settings.protocol == "3.5" and not tinytuya.AESCipher.CRYPTOLIB_HAS_GCM:
        return ProbeResult(error=Error.PROTOCOL)
    try:
        if len(settings.local_key.encode("latin1")) != 16:
            return ProbeResult(error=Error.AUTHENTICATION)
    except UnicodeError:
        return ProbeResult(error=Error.AUTHENTICATION)
    device = None
    try:
        if deadline is None:
            deadline = monotonic() + settings.connection_timeout
        device = _BoundedDevice(settings, _unicast_address(address), deadline)
        response = device.status()
        if response is None and device.socket is not None and device.failure is None:
            # A device can report DPS on the same socket after an ACK or rejection.
            response = device.receive()
        return _status_result(device, settings, response)
    except TimeoutError:
        return ProbeResult(error=Error.TIMEOUT)
    except OSError, ValueError:
        return ProbeResult(error=Error.UNREACHABLE)
    except Exception:
        # Device/decoder failures can contain payloads or keys in exceptions.
        return ProbeResult(error=Error.TRANSPORT)
    finally:
        if device is not None:
            device.close()


async def async_probe(
    hass: HomeAssistant, settings: Settings, host: str
) -> ProbeResult:
    """Run networking in HA's executor and keep ownership until its socket closes."""
    deadline = monotonic() + settings.connection_timeout
    try:
        try:
            address = _unicast_address(host)
        except ValueError:
            async with asyncio.timeout(deadline - monotonic()):
                address = await _resolve_host(hass, host)
    except TimeoutError:
        return ProbeResult(error=Error.TIMEOUT)
    except OSError:
        return ProbeResult(error=Error.UNREACHABLE)
    job = hass.async_add_executor_job(probe, settings, address, deadline)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                continue
        raise
