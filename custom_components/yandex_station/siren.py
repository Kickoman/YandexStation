"""Local Saturn siren. The hub never receives an indefinite alarm."""

import asyncio
import logging

from homeassistant.components.siren import (
    ATTR_DURATION,
    ATTR_TONE,
    SirenEntity,
    SirenEntityFeature,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.exceptions import HomeAssistantError

from .core.const import DOMAIN
from .core.hub_buzzer import MAX_SIREN_SECONDS, SIREN_TONES
from .hass.hub import HubEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    quasar = hass.data[DOMAIN][entry.unique_id]
    async_add_entities([
        HubSiren(hub)
        for hub in quasar.hubs.values() if hub.has_buzzer and hub.local_enabled
    ])


class HubSiren(HubEntity, SirenEntity):
    """Send one bounded segment at a time, using the existing LAN session."""

    _attr_entity_category = None
    _attr_assumed_state = True
    _attr_available_tones = list(SIREN_TONES)
    _attr_supported_features = (
        SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF
        | SirenEntityFeature.TONES | SirenEntityFeature.DURATION
    )

    def __init__(self, hub):
        super().__init__(hub, "siren")
        self._task = None
        self._closing = False
        self._unconfirmed = None
        self._tone = None
        self._duration = None

    @property
    def available(self):
        # Never hide the stop control during a run.
        return self.hub.siren_active or (
            self.hub.local_ready and self.hub.transport != "cloud"
        )

    @property
    def is_on(self):
        if self._unconfirmed is self.hub.last_sound:
            return None
        return self.hub.siren_active

    @property
    def extra_state_attributes(self):
        if not self.hub.siren_active:
            return {}
        return {ATTR_TONE: self._tone, ATTR_DURATION: self._duration}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._shutdown)
        )

    async def async_will_remove_from_hass(self):
        await self._shutdown()
        await super().async_will_remove_from_hass()

    async def _shutdown(self, event=None):
        self._closing = True
        # Also wait for a start already holding the lock. Sending the first
        # segment may still be awaiting acknowledgement when HA shuts down.
        try:
            await self.async_turn_off()
        except HomeAssistantError:
            _LOGGER.warning("Saturn did not confirm shutdown of its last segment")

    def _report(self, tone, confirmed):
        self.hub.last_sound = {
            "result": "local_accepted" if confirmed else "local_unconfirmed",
            "transport": "local",
            "sound": "siren_" + (tone or "stop"),
        }
        self._unconfirmed = None if confirmed else self.hub.last_sound
        self.hub.dispatch_update("state", self.hub.values)

    async def _send(self, tone):
        # Even if the latest probe failed, try a requested stop using the
        # cached pinned connection details. Never request cloud credentials.
        if not self.hub.endpoint or (tone is not None and not self.available_for_start):
            raise HomeAssistantError("Локальная связь с сиреной недоступна.")
        endpoint = self.hub.endpoint
        try:
            await asyncio.wait_for(self.hub.local.siren(*endpoint, tone), 0.9)
        except Exception as exc:
            if endpoint == self.hub.endpoint and not self.hub.local.token:
                self.hub.values["local"] = False
            _LOGGER.debug("Saturn siren request failed (%s)", type(exc).__name__)
            raise HomeAssistantError(
                "Хаб не подтвердил команду сирены. Продление прекращено."
            ) from None

    @property
    def available_for_start(self):
        return not self._closing and self.hub.local_ready and self.hub.transport != "cloud"

    async def async_turn_on(self, **kwargs):
        tone = kwargs.get(ATTR_TONE, self.hub.siren_tone)
        duration = kwargs.get(ATTR_DURATION, self.hub.siren_duration)
        if tone not in SIREN_TONES:
            raise HomeAssistantError("Неизвестный тон сирены.")
        if type(duration) is not int or not 1 <= duration <= MAX_SIREN_SECONDS:
            raise HomeAssistantError("Укажите целое число секунд от 1 до 300.")
        async with self.hub.sound_lock:
            if self.hub.siren_active:
                # Duplicate automation triggers must not extend the deadline.
                return
            if not self.available_for_start:
                raise HomeAssistantError("Сирена требует локальной связи с хабом.")
            self._tone, self._duration = tone, duration
            start = asyncio.get_running_loop().time()
            try:
                await self._send(tone)
            except (HomeAssistantError, asyncio.CancelledError):
                self._report(tone, False)
                raise
            self.hub.siren_active = True
            self._task = self.hass.async_create_background_task(
                self._renew(start), "Saturn siren"
            )
            self._report(tone, True)

    async def _renew(self, start):
        # Use a monotonic schedule. Skip missed ticks instead of catching up.
        loop = asyncio.get_running_loop()
        for tick in range(1, self._duration + 1):
            due = start + tick
            await asyncio.sleep(max(0, due - loop.time()))
            async with self.hub.sound_lock:
                if self._task is not asyncio.current_task() or self._closing:
                    return
                if tick == self._duration:
                    # The last segment already has its own Note Off.
                    self._task = None
                    self.hub.siren_active = False
                    self.hub.dispatch_update("state", self.hub.values)
                    return
                if loop.time() - due > 0.25:
                    continue
                try:
                    await self._send(self._tone)
                except HomeAssistantError:
                    self._task = None
                    self.hub.siren_active = False
                    self._report(self._tone, False)
                    _LOGGER.warning("Saturn siren stopped renewing after a LAN failure")
                    return

    async def async_turn_off(self, **kwargs):
        async with self.hub.sound_lock:
            # A later notification supersedes an unconfirmed siren. Don't
            # silence it accidentally when unloading or retrying a stop.
            if self.is_on is False:
                return
            # Renewals take this same lock. No packet can start after this stop.
            if self._task is not None:
                task, self._task = self._task, None
                task.cancel()
            try:
                await self._send(None)
            except (HomeAssistantError, asyncio.CancelledError):
                self.hub.siren_active = False
                self._report(None, False)
                raise
            self.hub.siren_active = False
            self._report(None, True)
