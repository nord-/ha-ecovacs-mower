"""Which entries log in with login2: only those on Ecovacs' own servers.

login2 is the Ecovacs app's login (see ``deebot_patch/login2.py``). A
self-hosted server — bumper and the like — implements the older protocol the
library speaks, so the config flow and the controller keep the plain password
from it and its entries log in as before.

Home Assistant cannot be imported on Windows (``fcntl``), see
``tests/conftest.py``, so the imports live inside the tests and the file is
marked ``requires_ha``.
"""

from unittest.mock import patch

import pytest

from . import requires_ha

pytestmark = requires_ha

_AUTHENTICATOR = "custom_components.ecovacs_mower.config_flow.AccountAuthenticator"
_VALIDATE_MQTT = "custom_components.ecovacs_mower.config_flow._validate_mqtt"

AUTH = {
    "username": "someone@example.com",
    "password": "hunter2",
    "country": "SE",
}
SELF_HOSTED = {
    "override_rest_url": "http://bumper.local:8007",
    "override_mqtt_url": "mqtts://bumper.local:8883",
}


async def _configure(hass, mode: str, auth: dict[str, str]):
    from homeassistant.config_entries import SOURCE_USER

    from custom_components.ecovacs_mower.const import DOMAIN

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"mode": mode}
    )
    return await hass.config_entries.flow.async_configure(result["flow_id"], auth)


@pytest.mark.parametrize(
    ("mode", "auth", "password"),
    [
        ("cloud", AUTH, AUTH["password"]),
        ("self_hosted", AUTH | SELF_HOSTED, None),
    ],
)
async def test_the_config_flow_passes_the_password_only_to_the_cloud(
    hass, mode: str, auth: dict[str, str], password: str | None
) -> None:
    from homeassistant.data_entry_flow import FlowResultType

    with (
        patch(_AUTHENTICATOR, autospec=True) as authenticator,
        patch(_VALIDATE_MQTT, return_value={}),
    ):
        authenticator.return_value.account_credentials = None
        result = await _configure(hass, mode, auth)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert authenticator.call_args.kwargs["password"] == password


@pytest.mark.parametrize(
    ("override_rest_url", "login2"),
    [(None, True), (SELF_HOSTED["override_rest_url"], False)],
)
async def test_the_controller_uses_login2_only_against_ecovacs(
    hass, override_rest_url: str | None, login2: bool
) -> None:
    from homeassistant.const import (
        CONF_COUNTRY,
        CONF_DEVICE_ID,
        CONF_PASSWORD,
        CONF_USERNAME,
    )

    from custom_components.ecovacs_mower.const import CONF_OVERRIDE_REST_URL
    from custom_components.ecovacs_mower.controller import EcovacsController
    from custom_components.ecovacs_mower.deebot_patch.login2 import APP_VERSION

    config = {
        CONF_DEVICE_ID: "STABLE-ID",
        CONF_COUNTRY: "SE",
        CONF_USERNAME: "user@example.com",
        CONF_PASSWORD: "hunter2",
    }
    if override_rest_url:
        config[CONF_OVERRIDE_REST_URL] = override_rest_url
    controller = EcovacsController(hass, config)
    try:
        meta = controller._authenticator._auth_client._meta
        assert (meta["appVersion"] == APP_VERSION) is login2
    finally:
        await controller.teardown()
