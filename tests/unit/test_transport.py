"""Exercise the TinyTuya wire path without any real socket or device."""

import asyncio
from dataclasses import replace
import hmac
from importlib import import_module
import json
import logging
from os import urandom
import socket
from types import SimpleNamespace

import pytest
import tinytuya

from custom_components.tuya_local_extended.low_power import transport
from custom_components.tuya_local_extended.low_power.transport import (
    Error,
    async_probe,
    probe,
)
from custom_components.tuya_local_extended.models import Kind, Mapping, Settings

_KEY = "fake-key-1234567"
_ID = "fixture_device"
_HOST = "192.0.2.10"
_SETTINGS = Settings(_ID, _HOST, _KEY, "3.3", ())


def test_transport_contract_checks_version_and_hooks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert transport.is_supported()
    with monkeypatch.context() as patch:
        patch.setattr(tinytuya, "__version__", "9.0.0")
        assert not transport.is_supported()
    with monkeypatch.context() as patch:
        patch.setattr(tinytuya.Device, "_get_socket", lambda self: True)
        assert not transport.is_supported()
    with monkeypatch.context() as patch:
        patch.setattr(tinytuya.Device, "_negotiate_session_key", None)
        assert not transport.is_supported()


class Peer:
    """Minimal device-side TCP fixture with fragmented incoming replies."""

    def __init__(
        self,
        version: str,
        *,
        values: dict[str, object] | None = None,
        corrupt: bool = False,
        ack: bool = False,
        forbidden_id: bool = False,
        failure: OSError | None = None,
        disconnected: bool = False,
        device22: bool = False,
        status_retcode: int = 0,
        unsolicited_values: dict[str, object] | None = None,
    ) -> None:
        self.version = version
        self.values = values
        self.corrupt = corrupt
        self.ack = ack
        self.forbidden_id = forbidden_id
        self.failure = failure
        self.disconnected = disconnected
        self.device22 = device22
        self.status_retcode = status_retcode
        self.unsolicited_values = unsolicited_values
        self.key = _KEY.encode()
        self.client_nonce = b""
        self.device_nonce = b"pytestfake-nonce"
        self.buffer = b""
        self.connected = 0
        self.closed = False
        self.commands: list[int] = []
        self.client_ivs: list[bytes] = []

    def setsockopt(self, *args: object) -> None:
        pass

    def settimeout(self, timeout: float) -> None:
        assert 0 < timeout <= _SETTINGS.connection_timeout

    def connect(self, address: tuple[str, int]) -> None:
        assert address == (_HOST, 6668)
        self.connected += 1
        if self.failure:
            raise self.failure

    def close(self) -> None:
        self.closed = True

    def recv(self, length: int) -> bytes:
        if self.disconnected:
            return b""
        if not self.buffer:
            raise TimeoutError
        size = min(length, 3)
        result, self.buffer = self.buffer[:size], self.buffer[size:]
        return result

    def sendall(self, wire: bytes) -> None:
        assert not self.closed
        request = tinytuya.unpack_message(
            wire,
            hmac_key=self.key if self.version in ("3.4", "3.5") else None,
            no_retcode=True,
        )
        assert request.crc_good
        self.commands.append(request.cmd)
        if self.version == "3.5":
            self.client_ivs.append(request.iv)
        if request.cmd == tinytuya.SESS_KEY_NEG_START:
            self.client_nonce = (
                tinytuya.AESCipher(self.key).decrypt(request.payload, False, False)
                if self.version == "3.4"
                else request.payload
            )
            proof = hmac.digest(self.key, self.client_nonce, "sha256")
            self.buffer += self._reply(
                request.seqno, tinytuya.SESS_KEY_NEG_RESP, self.device_nonce + proof
            )
        elif request.cmd == tinytuya.SESS_KEY_NEG_FINISH:
            response = (
                tinytuya.AESCipher(self.key).decrypt(request.payload, False, False)
                if self.version == "3.4"
                else request.payload
            )
            assert response == hmac.digest(self.key, self.device_nonce, "sha256")
            cipher = tinytuya.AESCipher(self.key)
            seed = bytes(
                a ^ b for a, b in zip(self.client_nonce, self.device_nonce, strict=True)
            )
            if self.version == "3.4":
                self.key = cipher.encrypt(seed, False, pad=False)
            else:
                self.key = cipher.encrypt(
                    seed, False, pad=False, iv=self.client_nonce[:12]
                )[12:28]
        elif self.device22 and request.cmd == tinytuya.DP_QUERY:
            self.buffer += self._reply(request.seqno, request.cmd, b"data unvalid")
        elif self.values is not None:
            cmd = request.cmd
            if self.device22:
                assert cmd == tinytuya.CONTROL_NEW
                encrypted = (
                    request.payload[15:]
                    if request.payload.startswith(b"3.3")
                    else request.payload
                )
                query = json.loads(
                    tinytuya.AESCipher(self.key).decrypt(encrypted, False)
                )
                assert query["dps"] == {"1": None, "19": None}
            status = {"dps": self.values}
            if self.forbidden_id:
                status["devId"] = "different_device"
            if self.ack:
                self.buffer += self._reply(request.seqno, cmd, b"")
                cmd = tinytuya.STATUS
            report = self._reply(
                request.seqno,
                cmd,
                json.dumps(status).encode(),
                retcode=self.status_retcode,
            )
            if self.corrupt:
                report = report[:-5] + bytes((report[-5] ^ 1,)) + report[-4:]
            self.buffer += report
            if self.unsolicited_values is not None:
                self.buffer += self._reply(
                    request.seqno + 1,
                    tinytuya.STATUS,
                    json.dumps({**status, "dps": self.unsolicited_values}).encode(),
                )

    def _reply(
        self, sequence: int, command: int, payload: bytes, *, retcode: int = 0
    ) -> bytes:
        if self.version == "3.5":
            message = tinytuya.TuyaMessage(
                sequence,
                command,
                retcode,
                payload,
                0,
                True,
                tinytuya.PREFIX_6699_VALUE,
                urandom(12),
            )
            return tinytuya.pack_message(message, hmac_key=self.key)
        payload = (
            tinytuya.AESCipher(self.key).encrypt(payload, False) if payload else b""
        )
        message = tinytuya.TuyaMessage(
            sequence,
            command,
            None,
            retcode.to_bytes(4, "big") + payload,
            0,
            True,
            tinytuya.PREFIX_55AA_VALUE,
        )
        return tinytuya.pack_message(
            message, hmac_key=self.key if self.version == "3.4" else None
        )


def _attach(monkeypatch: pytest.MonkeyPatch, peer: Peer) -> None:
    # Replace the reference in TinyTuya only. Pytest and HA retain real sockets.
    module = import_module("tinytuya.core.XenonDevice")
    monkeypatch.setattr(
        module,
        "socket",
        SimpleNamespace(
            AF_INET=socket.AF_INET,
            AF_INET6=socket.AF_INET6,
            SOCK_STREAM=socket.SOCK_STREAM,
            IPPROTO_TCP=socket.IPPROTO_TCP,
            TCP_NODELAY=socket.TCP_NODELAY,
            timeout=TimeoutError,
            socket=lambda *_: peer,
        ),
    )


@pytest.mark.parametrize("version", ["3.3", "3.4", "3.5"])
@pytest.mark.parametrize("ack", [False, True])
def test_query_returns_real_dps_and_closes_socket(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    version: str,
    ack: bool,
) -> None:
    peer = Peer(version, values={"1": -23, "2": 55}, ack=ack)
    _attach(monkeypatch, peer)
    with caplog.at_level(logging.DEBUG, logger="tinytuya"):
        result = probe(replace(_SETTINGS, protocol=version), _HOST)
    assert result.authenticated
    assert result.values == {"1": -23, "2": 55}
    assert result.protocol == version
    assert result.error is None
    assert _KEY not in caplog.text
    assert peer.connected == 1 and peer.closed
    assert set(peer.commands).issubset({3, 5, 10, 16})
    if version == "3.5":
        assert len(peer.client_ivs) == len(set(peer.client_ivs)) == 3
        assert b"0123456789ab" not in peer.client_ivs


def test_device22_read_requests_configured_dps(monkeypatch: pytest.MonkeyPatch) -> None:
    peer = Peer("3.3", values={"19": 55}, device22=True)
    _attach(monkeypatch, peer)
    settings = replace(_SETTINGS, mappings=(Mapping(Kind.HUMIDITY, "19"),))
    assert probe(settings, _HOST).values == {"19": 55}
    assert peer.commands == [tinytuya.DP_QUERY, tinytuya.CONTROL_NEW]
    assert peer.connected == 1 and peer.closed


@pytest.mark.parametrize("version", ["3.3", "3.4", "3.5"])
def test_reject_packet_with_corrupted_integrity(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    peer = Peer(version, values={"1": 19}, corrupt=True)
    _attach(monkeypatch, peer)
    result = probe(replace(_SETTINGS, protocol=version), _HOST)
    expected = Error.PROTOCOL if version == "3.3" else Error.AUTHENTICATION
    assert result.error is expected and not result.authenticated
    assert result.values == {}
    assert peer.connected == 1 and peer.closed


@pytest.mark.parametrize(
    "failure, expected",
    [(ConnectionRefusedError(), Error.UNREACHABLE), (TimeoutError(), Error.TIMEOUT)],
)
def test_connect_failure_is_classified(
    monkeypatch: pytest.MonkeyPatch, failure: OSError, expected: Error
) -> None:
    peer = Peer("3.4", failure=failure)
    _attach(monkeypatch, peer)
    result = probe(replace(_SETTINGS, protocol="3.4"), _HOST)
    assert not result.authenticated and result.error is expected
    assert peer.connected == 1 and peer.closed


def test_authenticated_session_without_measurement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = Peer("3.4", values=None)
    _attach(monkeypatch, peer)
    result = probe(replace(_SETTINGS, protocol="3.4"), _HOST)
    assert result.authenticated and result.error is Error.NO_DPS
    assert result.values == {} and result.protocol == "3.4"
    assert peer.closed


@pytest.mark.parametrize("version", ["3.4", "3.5"])
def test_rejected_query_in_verified_session_supplies_no_dps(
    monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    peer = Peer(version, values={"1": 19}, status_retcode=1)
    _attach(monkeypatch, peer)

    result = probe(replace(_SETTINGS, protocol=version), _HOST)

    assert result.authenticated and result.error is Error.NO_DPS
    assert result.values == {} and result.protocol == version
    assert peer.connected == 1 and peer.closed


@pytest.mark.parametrize("version", ["3.4", "3.5"])
@pytest.mark.parametrize("forbidden_id", [False, True])
def test_rejected_query_can_be_followed_by_an_unsolicited_report(
    monkeypatch: pytest.MonkeyPatch, version: str, forbidden_id: bool
) -> None:
    peer = Peer(
        version,
        values={"1": 19, "2": 50},
        status_retcode=1,
        unsolicited_values={"1": 20},
        forbidden_id=forbidden_id,
    )
    _attach(monkeypatch, peer)

    result = probe(replace(_SETTINGS, protocol=version), _HOST)

    if forbidden_id:
        assert not result.authenticated and result.error is Error.PROTOCOL
        assert result.values == {}
    else:
        assert result.authenticated and result.error is None
        assert result.values == {"1": 20} and result.protocol == version
    assert peer.commands == [
        tinytuya.SESS_KEY_NEG_START,
        tinytuya.SESS_KEY_NEG_FINISH,
        tinytuya.DP_QUERY_NEW,
    ]
    assert peer.connected == 1 and peer.closed


def test_socket_disconnect_does_not_renew_contact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = Peer("3.3", disconnected=True)
    _attach(monkeypatch, peer)
    result = probe(_SETTINGS, _HOST)
    assert not result.authenticated and result.error is Error.UNREACHABLE
    assert peer.connected == 1 and peer.closed


def test_explicit_wrong_identity_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    peer = Peer("3.3", values={"1": 19}, forbidden_id=True)
    _attach(monkeypatch, peer)
    result = probe(_SETTINGS, _HOST)
    assert not result.authenticated and result.error is Error.PROTOCOL
    assert result.values == {}


def test_invalid_settings_do_not_open_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    peer = Peer("3.3")
    _attach(monkeypatch, peer)
    assert (
        probe(replace(_SETTINGS, local_key="invalid"), _HOST).error
        == Error.AUTHENTICATION
    )
    assert probe(replace(_SETTINGS, protocol="3.1"), _HOST).error == Error.PROTOCOL
    assert peer.connected == 0


def test_partial_reads_share_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    peer = Peer("3.3", values={"1": 19})
    _attach(monkeypatch, peer)
    ticks = iter((0.0, 0.1, 2.9, 2.95, 3.0))
    monkeypatch.setattr(transport, "monotonic", lambda: next(ticks))
    result = probe(_SETTINGS, _HOST)
    assert not result.authenticated and result.error is Error.TIMEOUT
    assert peer.connected == 1 and peer.closed


async def test_cancellation_keeps_ownership_until_worker_finishes() -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    worker = loop.create_future()

    def submit(*args: object) -> asyncio.Future:
        started.set()
        return worker

    task = loop.create_task(
        async_probe(SimpleNamespace(async_add_executor_job=submit), _SETTINGS, _HOST)
    )
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done() and not worker.cancelled()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done() and not worker.cancelled()
    worker.set_result(transport.ProbeResult(error=Error.UNREACHABLE))
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_stalled_dns_times_out_and_does_not_start_tcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    complete = asyncio.Event()
    calls = []

    async def getaddrinfo(host: str, *args: object, **kwargs: object) -> list:
        calls.append(host)
        await complete.wait()
        raise OSError

    def submit(*args: object) -> asyncio.Future:
        pytest.fail("A DNS timeout must not submit a TCP probe")

    hass = SimpleNamespace(
        data={},
        loop=SimpleNamespace(create_task=loop.create_task, getaddrinfo=getaddrinfo),
        async_add_executor_job=submit,
    )
    monkeypatch.setattr(transport, "MAX_CONCURRENT_PROBES", 1)
    settings = replace(_SETTINGS, connection_timeout=0.01)
    host = "fixture.test"
    try:
        assert (await async_probe(hass, settings, host)).error is Error.TIMEOUT
        assert (await async_probe(hass, settings, host)).error is Error.TIMEOUT
        assert (
            await async_probe(hass, settings, "another.test")
        ).error is Error.TIMEOUT
        assert calls == [host]
    finally:
        lookup = hass.data[transport._DNS_TASKS_KEY][host]
        complete.set()
        assert await lookup is None
    assert hass.data[transport._DNS_TASKS_KEY] == {}


async def test_hostname_resolves_to_numeric_address_before_submission() -> None:
    loop = asyncio.get_running_loop()

    async def getaddrinfo(host: str, *args: object, **kwargs: object) -> list:
        assert host == "fixture.test" and kwargs["family"] == socket.AF_INET
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("224.0.0.3", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (_HOST, 0)),
        ]

    def submit(worker, settings, address, deadline):
        assert worker is probe and settings is _SETTINGS and address == _HOST
        assert 0 < deadline - transport.monotonic() <= _SETTINGS.connection_timeout
        result = loop.create_future()
        result.set_result(transport.ProbeResult(error=Error.NO_DPS))
        return result

    hass = SimpleNamespace(
        data={},
        loop=SimpleNamespace(create_task=loop.create_task, getaddrinfo=getaddrinfo),
        async_add_executor_job=submit,
    )
    assert (await async_probe(hass, _SETTINGS, "fixture.test")).error is Error.NO_DPS
