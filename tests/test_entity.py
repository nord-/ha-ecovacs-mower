"""The entity base class: the shared command wrapper and the device info.

Imports Home Assistant, so the imports live inside the tests and the file is
marked ``requires_ha``. The source of truth is CI on ubuntu-latest.
"""

import logging

import pytest

from tests import requires_ha

pytestmark = requires_ha


def _entity(response: dict) -> object:
    """An entity whose device answers *response* to any command."""
    from unittest.mock import AsyncMock, MagicMock

    from homeassistant.helpers.entity import EntityDescription

    from custom_components.ecovacs_mower.entity import EcovacsEntity

    class _Entity(EcovacsEntity[object]):
        entity_description = EntityDescription(key="test")

    device = MagicMock()
    device.device_info = {"did": "did"}
    device.execute_command = AsyncMock(return_value=response)
    return _Entity(device, object())


async def test_unconfirmed_command_is_logged_under_this_integration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The point of the wrapper: a line the integration page's log filter finds.

    That filter is the literal domain string, so what matters is not only that
    something is logged but that the logger name carries ``ecovacs_mower``.
    """
    from deebot_client.commands.json.charge_state import GetChargeState

    with caplog.at_level(logging.WARNING):
        await _entity({})._execute_command(GetChargeState())

    # Filtered so an unrelated WARNING+ from hass or deebot_client during the
    # call can't fail this for a reason that has nothing to do with the wrapper.
    records = [r for r in caplog.records if r.name.startswith("custom_components.ecovacs_mower")]
    assert len(records) == 1
    record = records[0]
    assert "ecovacs_mower" in record.name
    assert GetChargeState.NAME in record.getMessage()


async def test_confirmed_command_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from deebot_client.commands.json.charge_state import GetChargeState

    with caplog.at_level(logging.WARNING):
        await _entity({"ret": "ok"})._execute_command(GetChargeState())

    assert not caplog.records


async def test_an_unconfirmed_command_names_the_family(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A user asked to send logs must not be shown the wrong command name: the
    wrapper's NAME stays "clean" even when clean_V2 is what went out.

    Uses ``CleanMower`` rather than ``GetChargeState``: since entity.py only
    names the family for a command the family switch actually applies to (see
    ``test_the_family_is_not_named_for_a_command_without_one`` below),
    exercising the "family gets named" path needs one of the two commands
    that have one.
    """
    from deebot_client.models import CleanAction

    from custom_components.ecovacs_mower.deebot_patch.commands import CleanMower
    from custom_components.ecovacs_mower.deebot_patch.families import (
        Family,
        commit,
        reset,
    )

    commit("did", Family.V2)
    try:
        with caplog.at_level(logging.WARNING):
            await _entity({})._execute_command(CleanMower(CleanAction.START))
    finally:
        reset()

    # `commit()` above logs its own INFO record, ahead of the `at_level`
    # block that only takes effect once entered — so without the level check
    # here, that unrelated record (captured because pytest_homeassistant sets
    # the root logger to DEBUG under `-v`, as CI runs it) would double this
    # list and fail the test for a reason that has nothing to do with the
    # wrapper.
    records = [
        r
        for r in caplog.records
        if r.name.startswith("custom_components.ecovacs_mower")
        and r.levelno >= logging.WARNING
    ]
    assert len(records) == 1
    message = records[0].getMessage()
    assert CleanMower.NAME in message
    assert str(Family.V2) in message


async def test_an_unconfirmed_command_names_both_families_on_a_double_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A double failure sends both delegates but commits neither (issue #42):
    the warning must not understate that by naming only the family that was
    current before the attempt.
    """
    from deebot_client.models import CleanAction

    from custom_components.ecovacs_mower.deebot_patch.commands import CleanMower
    from custom_components.ecovacs_mower.deebot_patch.families import (
        Family,
        note_attempt,
        reset,
    )

    note_attempt("did", Family.NON_V2, Family.V2)
    try:
        with caplog.at_level(logging.WARNING):
            await _entity({})._execute_command(CleanMower(CleanAction.START))
    finally:
        reset()

    records = [
        r for r in caplog.records if r.name.startswith("custom_components.ecovacs_mower")
    ]
    assert len(records) == 1
    assert "non-V2 and V2" in records[0].getMessage()


async def test_the_family_is_not_named_for_a_command_without_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Charge has no V2/non-V2 dialect; naming a family for it would claim one.

    Uses ``GetChargeState`` as the stand-in for "a command without a family":
    it is a plain library command, not one of the two ``_AdaptiveFamily``
    wrappers.
    """
    from deebot_client.commands.json.charge_state import GetChargeState

    with caplog.at_level(logging.WARNING):
        await _entity({})._execute_command(GetChargeState())

    records = [r for r in caplog.records if r.name.startswith("custom_components.ecovacs_mower")]
    assert len(records) == 1
    assert "family" not in records[0].getMessage()


def _locked_entity(*, locked: bool):
    """An entity on a real bus, registered as a mower, with the lock as given."""
    from unittest.mock import AsyncMock, MagicMock, Mock

    from deebot_client.event_bus import EventBus
    from homeassistant.helpers.entity import EntityDescription

    from custom_components.ecovacs_mower.deebot_patch.state_precedence import (
        register,
    )
    from custom_components.ecovacs_mower.entity import EcovacsEntity

    class _Entity(EcovacsEntity[object]):
        entity_description = EntityDescription(key="test")

    bus = EventBus(AsyncMock(), Mock(get_refresh_commands=lambda _event: []))
    register(bus).locked = locked
    device = MagicMock()
    device.device_info = {"did": "did"}
    # The real bus, not a mock: the lock lookup is keyed by it.
    device.events = bus
    bus.request_refresh = Mock()
    device.execute_command = AsyncMock(return_value={"ret": "ok"})
    return _Entity(device, object()), device


async def test_a_command_to_a_locked_mower_is_refused_with_the_reason() -> None:
    """Issue #99. The mower discards it silently, so the call must not look fine."""
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.ecovacs_mower.deebot_patch.commands import CleanMower
    from deebot_client.models import CleanAction

    entity, device = _locked_entity(locked=True)

    with pytest.raises(HomeAssistantError, match="panel is locked"):
        await entity._execute_command(CleanMower(CleanAction.START))

    device.execute_command.assert_not_called()


async def test_a_refusal_asks_the_mower_for_its_protection_state_again() -> None:
    """A released lock whose push was lost must not refuse commands forever."""
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.ecovacs_mower.deebot_patch.commands import CleanMower
    from custom_components.ecovacs_mower.deebot_patch.messages import (
        MowerProtectStateEvent,
    )
    from deebot_client.models import CleanAction

    entity, device = _locked_entity(locked=True)

    with pytest.raises(HomeAssistantError):
        await entity._execute_command(CleanMower(CleanAction.START))

    device.events.request_refresh.assert_called_once_with(MowerProtectStateEvent)


async def test_a_read_still_goes_to_a_locked_mower() -> None:
    from deebot_client.commands.json.charge_state import GetChargeState

    entity, device = _locked_entity(locked=True)

    assert await entity._execute_command(GetChargeState()) is True

    device.execute_command.assert_awaited_once()


async def test_an_unlocked_mower_gets_its_commands() -> None:
    from custom_components.ecovacs_mower.deebot_patch.commands import CleanMower
    from deebot_client.models import CleanAction

    entity, device = _locked_entity(locked=False)

    assert await entity._execute_command(CleanMower(CleanAction.START)) is True

    device.execute_command.assert_awaited_once()


def _device_info_entity(
    *, nick: str | None, device_name: str | None, mac: str | None
) -> object:
    """An entity whose device reports the optional fields given; None is absent."""
    from unittest.mock import MagicMock

    from homeassistant.helpers.entity import EntityDescription

    from custom_components.ecovacs_mower.entity import EcovacsEntity

    class _Entity(EcovacsEntity[object]):
        entity_description = EntityDescription(key="test")

    api_info = {"did": "test-did", "name": "test-serial", "class": "77atlz"}
    if nick is not None:
        api_info["nick"] = nick
    if device_name is not None:
        api_info["deviceName"] = device_name
    device = MagicMock()
    device.device_info = api_info
    device.fw_version = "1.0.0"
    device.mac = mac
    return _Entity(device, object())


def _expected_device_info(**optional: object) -> object:
    """The device info of ``_device_info_entity``, with *optional* on top."""
    from homeassistant.helpers.device_registry import DeviceInfo

    from custom_components.ecovacs_mower.const import DOMAIN

    return DeviceInfo(
        identifiers={(DOMAIN, "test-did")},
        manufacturer="Ecovacs",
        sw_version="1.0.0",
        serial_number="test-serial",
        model_id="77atlz",
        **optional,
    )


async def test_device_info_carries_the_reported_name_model_and_mac() -> None:
    from homeassistant.helpers import device_registry as dr

    entity = _device_info_entity(
        nick="GOAT", device_name="GOAT G1", mac="00:00:00:00:00:01"
    )

    assert entity.device_info == _expected_device_info(
        name="GOAT",
        model="GOAT G1",
        connections={(dr.CONNECTION_NETWORK_MAC, "00:00:00:00:00:01")},
    )


async def test_device_info_leaves_unreported_fields_unset() -> None:
    """Absent, not None: None is a value the registry would store.

    The comparison tells the two apart on both shapes of ``DeviceInfo``: a
    missing key on the TypedDict of older releases, ``Undefined`` on the
    dataclass of 2026.12 and later.
    """
    entity = _device_info_entity(nick=None, device_name=None, mac=None)

    assert entity.device_info == _expected_device_info()


async def test_device_info_is_never_set_by_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HA 2026.12 made ``DeviceInfo`` a dataclass that warns when a field is set
    by key, and 2027.12 drops that. The release CI installs still has the
    TypedDict, which takes it silently, so a dict that refuses it stands in for
    ``DeviceInfo`` here.
    """
    from custom_components.ecovacs_mower import entity as entity_module

    class _NoItemAssignment(dict):
        def __setitem__(self, key: str, value: object) -> None:
            raise AssertionError(f"DeviceInfo[{key!r}] set after construction")

    monkeypatch.setattr(entity_module, "DeviceInfo", _NoItemAssignment)
    entity = _device_info_entity(
        nick="GOAT", device_name="GOAT G1", mac="00:00:00:00:00:01"
    )

    assert {"name", "model", "connections"} <= set(entity.device_info)
