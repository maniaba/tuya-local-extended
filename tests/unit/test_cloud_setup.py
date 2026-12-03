"""Exercise the one-time Smart Life SDK boundary with fake responses."""

from concurrent.futures import ThreadPoolExecutor
import logging
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from requests import Response

from custom_components.tuya_local_extended import cloud_setup
from custom_components.tuya_local_extended.cloud_setup import (
    CloudDevice,
    SmartLifeError,
    SmartLifeSetup,
)

USER_CODE = "TstA47"
QR_TOKEN = "test-qr-token"
LOCAL_KEY = "fixture_" + "key_only"
OTHER_KEY = "fixture_" + "key_else"
ENDPOINT = "https://apigw.tuyaeu.com"
TOKEN_INFO = {
    "t": 1000,
    "uid": "fake-account",
    "expire_time": 3600,
    "access_token": "fake-access",
    "refresh_token": "fake-refresh",
}


@pytest.fixture
def sdk(monkeypatch):
    """Replace the SDK entry points so nothing can contact a real account."""
    login_session = Mock()
    api_session = Mock()
    login = Mock(session=login_session)
    login.qr_code.return_value = {"success": True, "result": {"qrcode": QR_TOKEN}}
    login.login_result.return_value = (
        True,
        {"terminal_id": "fake-terminal", "endpoint": f"{ENDPOINT}/", **TOKEN_INFO},
    )
    manager = Mock()
    manager.customer_api.session = api_session
    login_factory = Mock(return_value=login)
    manager_factory = Mock(return_value=manager)
    monkeypatch.setattr(cloud_setup, "LoginControl", login_factory)
    monkeypatch.setattr(cloud_setup, "Manager", manager_factory)
    return SimpleNamespace(
        login=login,
        login_session=login_session,
        login_factory=login_factory,
        api=manager.customer_api,
        api_session=api_session,
        manager=manager,
        manager_factory=manager_factory,
    )


def response(*rows):
    """Make the decrypted SDK listing shape."""
    return {"success": True, "result": list(rows)}


def test_request_code_uses_sdk_login_contract(sdk):
    assert SmartLifeSetup().request_code(USER_CODE) == QR_TOKEN
    sdk.login.qr_code.assert_called_once_with(
        "HA_3y9q4ak7g4ephrvke", "haauthorize", USER_CODE
    )
    sdk.login_session.close.assert_called_once_with()
    sdk.login.login_result.assert_not_called()
    sdk.manager_factory.assert_not_called()


def test_listing_reuses_setup_session_and_only_fetches_eligible_metadata(sdk):
    sdk.api.get.side_effect = [
        response({"ownerId": 123}, {"ownerId": "also-home"}),
        response(
            {
                "id": "outside",
                "name": " Yard sensor ",
                "local_key": LOCAL_KEY,
                "online": False,
                "product_id": "test_product",
                "ip": "192.0.2.55",
                "status": [{"code": "temp_current", "value": 253}],
            },
            {"id": "gateway_child", "local_key": LOCAL_KEY, "sub": True},
            {"id": "node_child", "local_key": LOCAL_KEY, "node_id": "002"},
            {"id": "missing_key", "local_key": ""},
            {"id": "bad_key", "local_key": "é" * 15 + "❄"},
            {"id": "bad/id", "local_key": LOCAL_KEY},
        ),
        response(
            {
                "id": "inside",
                "name": "Basement sensor",
                "local_key": OTHER_KEY,
                "product_id": "unexpected/product",
            }
        ),
    ]

    devices = SmartLifeSetup().devices(USER_CODE, QR_TOKEN)

    assert devices == (
        CloudDevice("inside", "Basement sensor", OTHER_KEY),
        CloudDevice("outside", "Yard sensor", LOCAL_KEY, "test_product"),
    )
    assert LOCAL_KEY not in repr(devices)
    assert OTHER_KEY not in repr(devices)
    assert "192.0.2.55" not in repr(devices)
    assert not hasattr(devices[1], "status")
    assert not hasattr(devices[1], "ip")
    sdk.login.login_result.assert_called_once_with(
        QR_TOKEN, "HA_3y9q4ak7g4ephrvke", USER_CODE
    )
    sdk.manager_factory.assert_called_once_with(
        "HA_3y9q4ak7g4ephrvke", USER_CODE, "fake-terminal", ENDPOINT, TOKEN_INFO
    )
    assert sdk.api.get.call_args_list == [
        call("/v1.0/m/life/users/homes"),
        call("/v1.0/m/life/ha/home/devices", {"homeId": "123"}),
        call("/v1.0/m/life/ha/home/devices", {"homeId": "also-home"}),
    ]
    sdk.manager.update_device_cache.assert_not_called()
    sdk.manager.refresh_mq.assert_not_called()
    sdk.manager.report_version.assert_not_called()
    sdk.login_session.close.assert_called_once_with()
    sdk.api_session.close.assert_called_once_with()
    assert sdk.login.session is sdk.api.session


@pytest.mark.parametrize("user_code", ["", "word&another=1", "☃", "x" * 33])
def test_invalid_user_code_stops_before_sdk_call(sdk, user_code):
    with pytest.raises(SmartLifeError, match="^cloud_user_code$"):
        SmartLifeSetup().request_code(user_code)
    sdk.login_factory.assert_not_called()


def test_failed_authorization_skips_account_listing(sdk):
    sdk.login.login_result.return_value = False, {"msg": f"unscanned {QR_TOKEN}"}
    with pytest.raises(SmartLifeError, match="^cloud_login_failed$"):
        SmartLifeSetup().devices(USER_CODE, QR_TOKEN)
    sdk.manager_factory.assert_not_called()


def test_sdk_payload_and_url_logging_is_suppressed_in_this_worker(sdk, caplog):
    sdk_logger = logging.getLogger("tuya_sharing")
    request_logger = logging.getLogger("urllib3.connectionpool")
    caplog.set_level(logging.DEBUG)
    with ThreadPoolExecutor(max_workers=1) as executor:

        def log_and_fail(*args):
            sdk_logger.error("decoded SDK response: %s", LOCAL_KEY)
            request_logger.debug("GET /qrcode/%s?code=%s", QR_TOKEN, USER_CODE)
            executor.submit(
                sdk_logger.warning, "another SDK worker still logs"
            ).result()
            raise RuntimeError(f"raw request failure for {QR_TOKEN}")

        sdk.login.login_result.side_effect = log_and_fail
        with pytest.raises(SmartLifeError, match="^cloud_unavailable$") as error:
            SmartLifeSetup().devices(USER_CODE, QR_TOKEN)

    assert error.value.__suppress_context__
    sdk_logger.warning("SDK logging restored after failure")
    assert "another SDK worker still logs" in caplog.text
    assert "SDK logging restored after failure" in caplog.text
    for secret in (LOCAL_KEY, USER_CODE, QR_TOKEN):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    "url",
    [
        "http://apigw.tuyaeu.com/example",
        "https://apigw.tuyaeu.com.example.org/example",
        "https://apigw.tuyaeu.com@192.0.2.55/example",
        "https://apigw.tuyaeu.com:444/example",
    ],
)
def test_setup_session_rejects_non_vendor_endpoints(monkeypatch, url):
    send = Mock(side_effect=AssertionError("unexpected request"))
    monkeypatch.setattr(cloud_setup.Session, "send", send)
    with cloud_setup._SetupSession() as session:
        with pytest.raises(SmartLifeError, match="^cloud_unavailable$"):
            session.request("GET", url)
    send.assert_not_called()


def test_setup_session_never_follows_redirects_and_bounds_http_timeout(monkeypatch):
    redirect = Response()
    redirect.status_code = 302
    redirect.headers["Location"] = "https://example.org/private"
    send = Mock(return_value=redirect)
    monkeypatch.setattr(cloud_setup.Session, "send", send)
    with cloud_setup._SetupSession() as session:
        with pytest.raises(SmartLifeError, match="^cloud_unavailable$"):
            session.request("GET", f"{ENDPOINT}/example", timeout=60)
    send.assert_called_once()
    prepared_request = send.call_args.args[0]
    assert prepared_request.method == "GET"
    assert prepared_request.url == f"{ENDPOINT}/example"
    assert send.call_args.kwargs["allow_redirects"] is False
    assert send.call_args.kwargs["timeout"] == 8.0
