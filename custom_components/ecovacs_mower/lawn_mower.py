"""The lawn_mower entity for Ecovacs GOAT."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from time import monotonic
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
from .deebot_patch.commands import AppPing, CleanMower
from .deebot_patch.hardware import profile_for_class
from .deebot_patch.messages import MowerJobEdgeEvent
from .deebot_patch.zonal import MowArea
from .entity import EcovacsEntity

_LOGGER = logging.getLogger(__name__)

# How long ``mow_area``'s ``trim`` waits for its mow to finish. Generous, since
# a mow can break off to charge; its only job is to keep a request whose ending
# was never heard from starting a trim after some mow days later.
_TRIM_REQUEST_MAX_AGE = 12 * 60 * 60  # seconds

# Between ending the trip home and starting the trim. The sequence has only been
# run on a GOAT A2000 LiDAR Pro (``0m52mf``), and with this delay.
_TRIM_START_DELAY = 5  # seconds


@dataclass(eq=False)
class _TrimRequest:
    """A trim waiting for the mow it was asked for with."""

    area_ids: list[int]
    requested_at: float
    mow_started: bool = False
    mow_finished: bool = False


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
        self._trim_request: _TrimRequest | None = None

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
            await self._continue_trim_request()

        # Subscribing is also the startup check: the bus hands over the last
        # event if it has one and otherwise refreshes for the first subscriber.
        self._subscribe(self._capability.state.event, on_status)
        self._subscribe(MowerJobEdgeEvent, self._on_job_edge)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Drop a trim still waiting; nothing would be left to start it."""
        self._trim_request = None
        await super().async_will_remove_from_hass()

    async def _on_job_edge(self, event: MowerJobEdgeEvent) -> None:
        """Follow the mow a trim is waiting for.

        The mower's own announcements rather than its state: they name the
        job type, and the stop says whether the job was completed or ended
        early, which RETURNING does not.
        """
        if (request := self._trim_request) is None:
            return
        if event.phase == "start":
            if event.job_type != "spotarea" or (
                request.mow_started and event.trigger == "app"
            ):
                self._drop_trim_request("another job started")
                return
            request.mow_started = True
        elif event.phase == "stop" and request.mow_started:
            # A stop before the start belongs to the job this mow replaced.
            if event.trigger != "workComplete":
                self._drop_trim_request("the mow was ended early")
                return
            request.mow_finished = True
            # Only when the trip home was reported first. Any other state is
            # from before the stop, and may still be the dock of a charge break.
            if self._attr_activity is LawnMowerActivity.RETURNING:
                await self._continue_trim_request()

    async def _continue_trim_request(self) -> None:
        """Start the waiting trim once its mow is done and the mower heads home.

        Not at the stop itself: the mower announces its trip home a couple of
        seconds later, and the sequence seen to work is ending that trip and
        then starting the trim.
        """
        request = self._trim_request
        if request is None or not request.mow_finished:
            return
        if self._attr_activity in (LawnMowerActivity.DOCKED, LawnMowerActivity.ERROR):
            self._drop_trim_request(f"the mower is {self._attr_activity}")
            return
        if self._attr_activity is not LawnMowerActivity.RETURNING:
            return
        if monotonic() - request.requested_at > _TRIM_REQUEST_MAX_AGE:
            self._drop_trim_request("the request is too old")
            return

        # Cleared by the first caller, so a repeated RETURNING starts nothing.
        request.mow_finished = False
        try:
            await self._execute_command(CleanMower(CleanAction.STOP))
            await asyncio.sleep(_TRIM_START_DELAY)
            if self._trim_request is not request:
                # Replaced or dropped by another call in the meantime.
                return
            self._trim_request = None
            await self.async_trim_area(request.area_ids)
        except HomeAssistantError as ex:
            self._drop_trim_request(str(ex))

    def _drop_trim_request(self, reason: str) -> None:
        """Forget the waiting trim, and say so: the user asked for it."""
        self._trim_request = None
        _LOGGER.warning("The trim after the mow was not started: %s", reason)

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

    async def async_mow_area(self, area_ids: list[int], trim: bool = False) -> None:
        """Start mowing the selected saved areas, and trim them afterwards."""
        area = self._capability.clean.action.area
        if area is not MowArea:
            raise HomeAssistantError(
                f"Mower class {self._device.device_info['class']} does not support zone mowing"
            )
        if trim:
            self._check_trimming()

        # Before the command, whose start announcement can beat its answer.
        # Without ``trim`` this also takes back an earlier request.
        self._trim_request = (
            _TrimRequest(area_ids, monotonic()) if trim else None
        )
        self._controller.start_polling(self._device)
        try:
            await self._execute_command(area(CleanMode.SPOT_AREA, area_ids, 1))
        except HomeAssistantError:
            # Refused, not merely unconfirmed: there is no mow to wait for.
            self._trim_request = None
            raise

    async def async_trim_area(self, area_ids: list[int]) -> None:
        """Start a trimming job on one or more saved areas."""
        self._check_trimming()

        self._trim_request = None
        self._controller.start_polling(self._device)
        await self._execute_command(MowTrim(area_ids))

    def _check_trimming(self) -> None:
        """Raise for a class whose trimming request was never confirmed."""
        device_class = self._device.device_info["class"]
        profile = profile_for_class(device_class)
        if profile is None or not profile.trim_mowing:
            raise HomeAssistantError(
                f"Mower class {device_class} does not support trimming"
            )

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
        if self._trim_request is not None:
            self._drop_trim_request("the mower was sent to its dock")
        await self._execute_command(self._capability.charge.execute())
