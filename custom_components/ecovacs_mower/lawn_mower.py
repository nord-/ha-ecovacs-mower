"""The lawn_mower entity for Ecovacs GOAT."""

from __future__ import annotations

import logging
from typing import override

from deebot_client.capabilities import Capabilities, DeviceType
from deebot_client.device import Device
from deebot_client.events import StateEvent
from deebot_client.models import CleanAction, CleanMode, State
from homeassistant.components.lawn_mower import (
    LawnMowerActivity,
    LawnMowerEntity,
    LawnMowerEntityEntityDescription,
    LawnMowerEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EcovacsMowerConfigEntry
from .controller import EcovacsController
from .deebot_patch.border import MowTrim
from .deebot_patch.commands import AppPing
from .deebot_patch.hardware import profile_for_class
from .deebot_patch.zonal import MowArea
from .entity import EcovacsEntity

_LOGGER = logging.getLogger(__name__)

# IDLE means "standing still", not "standing in the dock" — hence PAUSED.
# Docking is reported separately via onChargeInfo with state "idle", which
# deebot_patch.messages translates to State.DOCKED.
_STATE_TO_MOWER_STATE = {
    State.IDLE: LawnMowerActivity.PAUSED,
    State.CLEANING: LawnMowerActivity.MOWING,
    State.RETURNING: LawnMowerActivity.RETURNING,
    State.DOCKED: LawnMowerActivity.DOCKED,
    State.ERROR: LawnMowerActivity.ERROR,
    State.PAUSED: LawnMowerActivity.PAUSED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: EcovacsMowerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the lawn mowers."""
    controller = config_entry.runtime_data
    mowers = [
        EcovacsMower(device, controller)
        for device in controller.devices
        if device.capabilities.device_type is DeviceType.MOWER
    ]
    _LOGGER.debug("Adding mowers: %s", mowers)
    async_add_entities(mowers)


class EcovacsMower(EcovacsEntity[Capabilities], LawnMowerEntity):
    """An Ecovacs GOAT lawn mower.

    The periodic refresh that keeps the state honest even without a push
    lives in EcovacsController (see POLL_INTERVAL in const.py), not here: a
    disabled lawn_mower entity must not also starve the activity and
    mowing_progress/stats sensors of their five-minute update.
    """

    _attr_supported_features = (
        LawnMowerEntityFeature.DOCK
        | LawnMowerEntityFeature.PAUSE
        | LawnMowerEntityFeature.START_MOWING
    )

    entity_description = LawnMowerEntityEntityDescription(key="mower", name=None)

    def __init__(self, device: Device, controller: EcovacsController) -> None:
        """Initialize the lawn mower."""
        super().__init__(device, device.capabilities)
        self._controller = controller

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to state events."""
        await super().async_added_to_hass()

        async def on_status(event: StateEvent) -> None:
            activity = _STATE_TO_MOWER_STATE.get(event.state)
            if activity is None:
                _LOGGER.warning("Unhandled state from device: %s", event.state)
                return
            self._attr_activity = activity
            self.async_write_ha_state()

        # Subscribing is also the startup check: the bus hands over the last
        # event if it has one and otherwise refreshes for the first subscriber.
        self._subscribe(self._capability.state.event, on_status)

    @override
    async def async_update(self) -> None:
        """Ask for everything this mower is asked for.

        The mowing progress wants the same answer as the state, and one
        getStats notifies both StatsEvent and MowerStatsEvent, so refreshing
        StatsEvent here covers both.

        Refreshing StatsEvent rather than MowerStatsEvent is deliberate:
        Device.__init__ always subscribes to StatsEvent itself, so this keeps
        working even if the progress sensor is disabled — MowerStatsEvent's
        only subscriber.

        Also what the update_entity service calls, which stays reachable while
        docked on purpose: asking by hand is how the 2026-08-21 state was
        corrected in the first place (see POLL_INTERVAL in const.py).

        The state and the stats go through the controller, which asks for
        them the way its own tick does: in one ``getInfo`` on a class
        checked for it, as the two refreshes everywhere else (issue #85).
        Whatever else this entity subscribes to is refreshed as before.
        """
        for event_type in self._subscribed_events - {StateEvent}:
            self._device.events.request_refresh(event_type)
        await self._controller.refresh_state_and_stats(self._device)

    async def _clean_command(self, action: CleanAction) -> None:
        if action is CleanAction.START:
            # A command sent from HA never produces a StateEvent on its own —
            # only a confirmed push does — so the controller's own tick would
            # not restart on a dropped leaving-the-dock push without this
            # nudge.
            self._controller.start_polling(self._device)
        await self._execute_command(
            self._capability.clean.action.command(action)
        )

    async def async_mow_area(self, area_ids: list[int]) -> None:
        """Start mowing the selected saved areas."""
        area = self._capability.clean.action.area
        if area is not MowArea:
            raise HomeAssistantError(
                f"Mower class {self._device.device_info['class']} does not support zone mowing"
            )

        self._controller.start_polling(self._device)
        await self._execute_command(area(CleanMode.SPOT_AREA, area_ids, 1))

    async def async_trim_area(self, area_ids: list[int]) -> None:
        """Start a trimming job on one or more saved areas."""
        device_class = self._device.device_info["class"]
        profile = profile_for_class(device_class)
        if profile is None or not profile.trim_mowing:
            raise HomeAssistantError(
                f"Mower class {device_class} does not support trimming"
            )

        self._controller.start_polling(self._device)
        await self._execute_command(MowTrim(area_ids))

    async def async_app_ping(self) -> None:
        """Tell the mower the app is open, so it streams its map to everyone.

        Without it the mower sends ``onMapTrack`` only while the Ecovacs app
        is open, and the map's plan of what is left to mow stays empty; see
        ``AppPing``. One call holds for a while, not for good, so a caller
        wanting live progress repeats it — the app itself pings every two
        minutes. Nothing here repeats it on its own, on purpose: the traffic
        is the user's to decide on, not every installation's on every run.

        Gated on nothing, because the app pings whatever device it opens.
        Sent past ``_execute_command``, whose warning is for a command the
        mower should have confirmed: it never answers a ping, so every call
        would log one.
        """
        await self._device.execute_command(AppPing())

    @override
    async def async_start_mowing(self) -> None:
        """Start or resume mowing."""
        await self._clean_command(CleanAction.START)

    @override
    async def async_pause(self) -> None:
        """Pause mowing."""
        await self._clean_command(CleanAction.PAUSE)

    @override
    async def async_dock(self) -> None:
        """Send the mower back to the dock."""
        await self._execute_command(self._capability.charge.execute())
