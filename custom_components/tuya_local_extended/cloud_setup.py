"""One-time Smart Life authorization and device lookup."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
import re
from threading import get_ident
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from requests import PreparedRequest, Response, Session
from tuya_sharing import LoginControl, Manager

# Public Home Assistant application identifiers used by Tuya's QR login.
_CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
_SCHEMA = "haauthorize"
_USER_CODE = re.compile(r"[A-Za-z0-9]{1,32}")
_QR_TOKEN = re.compile(r"[A-Za-z0-9._~-]{1,512}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TUYA_DOMAIN = re.compile(r"apigw\.(?:iotbing|tuya(?:cn|eu|us|in))\.com")
_TOKEN_FIELDS = ("t", "uid", "expire_time", "access_token", "refresh_token")


class SmartLifeError(ValueError):
    """A safe, translatable setup error."""


@dataclass(frozen=True, slots=True)
class CloudDevice:
    """Cloud metadata needed for local configuration."""

    device_id: str
    name: str
    local_key: str = field(repr=False)
    product_id: str | None = None


class _QuietWorker(logging.Filter):
    """Keep SDK request and response logs out of this setup worker."""

    def __init__(self) -> None:
        super().__init__()
        self._worker_id = get_ident()

    def filter(self, record: logging.LogRecord) -> bool:
        return get_ident() != self._worker_id


@contextmanager
def _private_logging() -> Iterator[None]:
    # The SDK can print decrypted responses. urllib3 can print login URLs.
    loggers = tuple(
        logging.getLogger(name)
        for name in ("tuya_sharing", "urllib3.connectionpool", "urllib3.util.retry")
    )
    guard = _QuietWorker()
    for logger in loggers:
        logger.addFilter(guard)
    try:
        yield
    finally:
        for logger in loggers:
            logger.removeFilter(guard)


class _SetupSession(Session):
    """Limit this tool's HTTP requests to the vendor's HTTPS endpoints."""

    def __init__(self) -> None:
        super().__init__()
        self._deadline = monotonic() + 25

    def send(self, request: PreparedRequest, **kwargs: Any) -> Response:
        parsed = urlsplit(request.url or "")
        if (
            parsed.scheme != "https"
            or parsed.netloc != parsed.hostname
            or not _TUYA_DOMAIN.fullmatch(parsed.netloc)
        ):
            raise SmartLifeError("cloud_unavailable")
        remaining = self._deadline - monotonic()
        if remaining <= 0:
            raise SmartLifeError("cloud_unavailable")
        kwargs["timeout"] = min(8.0, remaining)
        kwargs["allow_redirects"] = False
        response = super().send(request, **kwargs)
        if 300 <= response.status_code < 400:
            raise SmartLifeError("cloud_unavailable")
        response.raise_for_status()
        return response


def _connection_info(item: dict[str, Any]) -> CloudDevice | None:
    device_id = item.get("id")
    local_key = item.get("local_key")
    if (
        item.get("sub")
        or item.get("node_id")
        or not isinstance(device_id, str)
        or not _ID.fullmatch(device_id)
        or not isinstance(local_key, str)
        or len(local_key) != 16
        or any(ord(character) > 255 for character in local_key)
    ):
        return None
    name = item.get("name")
    if not isinstance(name, str) or not (name := name.strip()[:100]):
        name = device_id
    product_id = item.get("product_id")
    return CloudDevice(
        device_id=device_id,
        name=name,
        local_key=local_key,
        product_id=product_id
        if isinstance(product_id, str) and _ID.fullmatch(product_id)
        else None,
    )


def _items(response: object) -> list[dict[str, Any]]:
    if not isinstance(response, dict) or response.get("success") is not True:
        raise SmartLifeError("cloud_unavailable")
    result = response.get("result")
    if not isinstance(result, list) or any(
        not isinstance(item, dict) for item in result
    ):
        raise SmartLifeError("cloud_unavailable")
    return result


class SmartLifeSetup:
    """Read credentials using a fresh, setup-only Smart Life authorization."""

    def request_code(self, user_code: str) -> str:
        """Request a short-lived QR token."""
        if not _USER_CODE.fullmatch(user_code):
            raise SmartLifeError("cloud_user_code")
        with _private_logging(), _SetupSession() as session:
            try:
                login = LoginControl()
                login.session.close()
                login.session = session
                response = login.qr_code(_CLIENT_ID, _SCHEMA, user_code)
                if response.get("success") is not True:
                    raise SmartLifeError("cloud_user_code")
                qr_token = response["result"]["qrcode"]
                if isinstance(qr_token, str) and _QR_TOKEN.fullmatch(qr_token):
                    return qr_token
            except SmartLifeError:
                raise
            except Exception:
                # SDK exceptions can include request URLs and response content.
                raise SmartLifeError("cloud_unavailable") from None
        raise SmartLifeError("cloud_unavailable")

    def devices(self, user_code: str, qr_token: str) -> tuple[CloudDevice, ...]:
        """Exchange QR authorization and fetch raw device metadata once."""
        if not _USER_CODE.fullmatch(user_code) or not _QR_TOKEN.fullmatch(qr_token):
            raise SmartLifeError("cloud_login_failed")
        with _private_logging(), _SetupSession() as session:
            try:
                login = LoginControl()
                login.session.close()
                login.session = session
                success, auth = login.login_result(qr_token, _CLIENT_ID, user_code)
                if not success:
                    raise SmartLifeError("cloud_login_failed")
                manager = Manager(
                    _CLIENT_ID,
                    user_code,
                    auth["terminal_id"],
                    auth["endpoint"].rstrip("/"),
                    {field: auth[field] for field in _TOKEN_FIELDS},
                )
                api = manager.customer_api
                api.session.close()
                api.session = session
                devices: dict[str, CloudDevice] = {}
                # Query only the listing APIs. The SDK's full cache also fetches
                # status and specs for every device and is unnecessary here.
                for home in _items(api.get("/v1.0/m/life/users/homes")):
                    response = api.get(
                        "/v1.0/m/life/ha/home/devices", {"homeId": str(home["ownerId"])}
                    )
                    for item in _items(response):
                        if device := _connection_info(item):
                            devices[device.device_id] = device
            except SmartLifeError:
                raise
            except Exception:
                raise SmartLifeError("cloud_unavailable") from None
        return tuple(
            sorted(devices.values(), key=lambda device: device.name.casefold())
        )
