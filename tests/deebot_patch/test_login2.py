"""login2 and the email risk check, from ``deebot_patch/login2.py``.

Like ``test_authentication.py``, the private api calls are stubbed on the
instance instead of served by a fake http server: what matters is which
request goes out with which fields. The last test here, with
``test_contract.py``, pins that the names stubbed still exist on
``_AuthClient``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from deebot_client.authentication import create_rest_config
from deebot_client.exceptions import (
    AuthenticationError,
    DeviceVerificationRequiredError,
)

from custom_components.ecovacs_mower.deebot_patch.authentication import (
    AccountAuthenticator,
)
from custom_components.ecovacs_mower.deebot_patch.login2 import (
    APP_VERSION,
    missing_login2_members,
)

ACCOUNT = {"access_token": "token-abc", "user_id": "uid-account"}

# What login2 answers for a device the account has not seen before, and what
# loginByRiskVerify answers once the emailed code is in: the shapes captured
# from gl-it-api on 2026-12-12, with the values replaced.
HIGH_RISK = {
    "loginResult": "HIGH_RISK",
    "riskTicket": "risk-ticket",
    "loginRiskScene": "NEW_DEVICE",
}
VERIFIED = {
    "uid": "uid-verified",
    "accessToken": "token-verified",
    "loginResult": "SUCCESS",
}


def _authenticator(
    *,
    country: str = "IT",
    password: str | None = "plain-password",
    account: dict[str, str] | None = None,
    on_account_credentials: Any = None,
) -> AccountAuthenticator:
    """Build an authenticator whose http session is never reached."""
    return AccountAuthenticator(
        create_rest_config(Mock(), device_id="deviceid", alpha_2_country=country),
        "someone@example.com",
        "passwordhash",
        password=password,
        account_credentials=account,
        on_account_credentials=on_account_credentials,
    )


def _stub(
    authenticator: AccountAuthenticator, v2_answers: dict[str, Any]
) -> dict[str, AsyncMock]:
    """Stub every request a login can make; v2 answers are keyed by endpoint."""
    client = authenticator._auth_client

    async def do_auth_response(url: str, params: dict[str, Any]) -> Any:
        endpoint = url.rsplit("/", 2)[-2] + "/" + url.rsplit("/", 1)[-1]
        return v2_answers[endpoint]

    mocks = {
        "do_auth_response": AsyncMock(side_effect=do_auth_response),
        "call_private_api": AsyncMock(return_value={"verifyId": "verify-id"}),
        "encrypt_account": AsyncMock(side_effect=lambda value: f"enc({value})"),
        "call_login_api": AsyncMock(),
        "auth_api": AsyncMock(return_value="authcode"),
        "login_by_it_token": AsyncMock(
            return_value={"userId": "uid-portal", "token": "portal-token"}
        ),
    }
    client._AuthClient__do_auth_response = mocks["do_auth_response"]
    client._AuthClient__call_private_api = mocks["call_private_api"]
    client._AuthClient__encrypt_account = mocks["encrypt_account"]
    client._AuthClient__call_login_api = mocks["call_login_api"]
    client._AuthClient__call_auth_api = mocks["auth_api"]
    client._AuthClient__call_login_by_it_token = mocks["login_by_it_token"]
    return mocks


def _v2_call(mocks: dict[str, AsyncMock], index: int) -> tuple[str, dict[str, Any]]:
    url, params = mocks["do_auth_response"].await_args_list[index].args
    return url, params


async def test_a_new_device_gets_the_risk_check_and_completes_with_the_code() -> None:
    captured: list[dict[str, str]] = []
    authenticator = _authenticator(on_account_credentials=captured.append)
    mocks = _stub(
        authenticator,
        {"user/login2": dict(HIGH_RISK), "user/loginByRiskVerify": dict(VERIFIED)},
    )

    with pytest.raises(DeviceVerificationRequiredError, match="NEW_DEVICE"):
        await authenticator.authenticate()

    url, params = _v2_call(mocks, 0)
    assert "/v2/private/it/EN/deviceid/global_e/3.16.1/" in url
    assert url.endswith("/user/login2")
    assert params["encryptAccount"] == "enc(someone@example.com)"
    assert params["encryptPwd"] == "enc(plain-password)"
    assert "authSign" in params
    mocks["call_login_api"].assert_not_awaited()

    await authenticator.request_device_verification_code()
    endpoint, request = mocks["call_private_api"].await_args.args
    assert endpoint == "user/sendEmailVerifyCode"
    assert request["verifyType"] == "EMAIL_LOGIN_RISK_CHECK"
    assert request["encryptEmail"] == "enc(someone@example.com)"

    credentials = await authenticator.verify_device(" 123456 ")
    url, params = _v2_call(mocks, 1)
    assert url.endswith(
        "/v2/private/it/EN/deviceid/global_e/3.16.1/google_play/1/user/loginByRiskVerify"
    )
    assert params["riskTicket"] == "risk-ticket"
    assert params["verifyId"] == "verify-id"
    assert params["verifyCode"] == "123456"
    assert credentials.token == "portal-token"
    # The pair the risk check answered is what later reloads renew from.
    assert captured == [{"access_token": "token-verified", "user_id": "uid-verified"}]

    await authenticator.teardown()


async def test_a_known_device_logs_in_without_a_code() -> None:
    authenticator = _authenticator()
    mocks = _stub(authenticator, {"user/login2": dict(VERIFIED)})

    credentials = await authenticator.authenticate()

    assert credentials.token == "portal-token"
    mocks["call_private_api"].assert_not_awaited()
    assert authenticator.account_credentials == {
        "access_token": "token-verified",
        "user_id": "uid-verified",
    }

    await authenticator.teardown()


async def test_any_other_login2_result_is_an_authentication_error() -> None:
    authenticator = _authenticator()
    _stub(authenticator, {"user/login2": {"loginResult": "LOCKED"}})

    with pytest.raises(AuthenticationError, match="LOCKED"):
        await authenticator.authenticate()

    await authenticator.teardown()


async def test_a_stored_account_pair_still_skips_the_password() -> None:
    authenticator = _authenticator(account=dict(ACCOUNT))
    mocks = _stub(authenticator, {})

    await authenticator.authenticate()

    mocks["do_auth_response"].assert_not_awaited()
    mocks["auth_api"].assert_awaited_once_with("token-abc", "uid-account")

    await authenticator.teardown()


async def test_a_stale_account_pair_falls_back_to_login2() -> None:
    authenticator = _authenticator(account=dict(ACCOUNT))
    mocks = _stub(authenticator, {"user/login2": dict(HIGH_RISK)})
    mocks["auth_api"].side_effect = AuthenticationError("expired")

    with pytest.raises(DeviceVerificationRequiredError):
        await authenticator.authenticate()

    assert _v2_call(mocks, 0)[0].endswith("/user/login2")
    mocks["call_login_api"].assert_not_awaited()

    await authenticator.teardown()


async def test_without_the_password_the_library_login_is_kept() -> None:
    authenticator = _authenticator(password=None)
    mocks = _stub(authenticator, {})
    mocks["call_login_api"].return_value = dict(VERIFIED)

    await authenticator.authenticate()

    mocks["call_login_api"].assert_awaited_once()
    mocks["do_auth_response"].assert_not_awaited()
    assert authenticator._auth_client._meta["appVersion"] != APP_VERSION

    await authenticator.teardown()


async def test_china_keeps_the_library_login() -> None:
    authenticator = _authenticator(country="CN")
    mocks = _stub(authenticator, {})
    mocks["call_login_api"].return_value = dict(VERIFIED)

    await authenticator.authenticate()

    mocks["call_login_api"].assert_awaited_once()
    mocks["do_auth_response"].assert_not_awaited()

    await authenticator.teardown()


async def test_verification_without_a_risk_ticket_is_the_library_one() -> None:
    # A DeviceVerificationRequiredError the server raised some other way, with
    # no ticket from login2: the code is requested and checked as before.
    authenticator = _authenticator()
    mocks = _stub(authenticator, {})

    await authenticator.request_device_verification_code()

    endpoint, request = mocks["call_private_api"].await_args.args
    assert endpoint == "user/sendEmailVerifyCode"
    assert request["verifyType"] == "EMAIL_VERIFY_DEVICE"

    await authenticator.teardown()


def test_the_library_has_every_member_login2_reaches() -> None:
    assert missing_login2_members() == ()
