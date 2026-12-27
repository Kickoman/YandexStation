"""Home Assistant registry and lifecycle for Yandex hubs."""

import asyncio
from datetime import timedelta

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo, Entity
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from ..core.const import DOMAIN
from ..core.hub import TRANSPORTS, SaturnHub
from ..core.hub_buzzer import MAX_SIREN_SECONDS, SIREN_TONES
from ..core.hub_sequence import SOUND_ID
from ..core.quasar_info import QUASAR_INFO, is_hub


def _timer(hub):
    @callback
    def check(now):
        hub.tick(now)

    return check


def setup_hubs(hass, entry, included):
    discovery = hass.data[DOMAIN].get("hub_discovery")
    for quasar, device, _ in included:
        if not is_hub(device):
            continue
        did = device["quasar_info"]["device_id"]
        if did in quasar.hubs:
            continue
        hub = quasar.hubs[did] = SaturnHub(quasar, device)
        if hub.local_enabled:
            hub.library = hass.data[DOMAIN].get("hub_library", {})
        hub.start(discovery, hass.async_create_task)
        entry.async_on_unload(hub.stop)
        entry.async_on_unload(
            async_track_time_interval(hass, _timer(hub), timedelta(minutes=2))
        )


class HubPreferences:
    """One local file per config entry. HA entity names may change freely."""

    def __init__(self, hass, entry):
        self.store = Store(hass, 1, f"{DOMAIN}.hubs.{entry.entry_id}")
        self.saved = {}
        self.lock = asyncio.Lock()

    async def load(self, hubs):
        self.saved = await self.store.async_load() or {}
        for hub in hubs:
            options = self.saved.get(hub.did, {})
            if options.get("transport") in TRANSPORTS:
                hub.transport = options["transport"]
            # Keep a missing library ID so a bad YAML edit cannot silently
            # turn an automation into a different sound after a restart.
            if isinstance(options.get("preset"), str) and SOUND_ID.fullmatch(options["preset"]):
                hub.preset = options["preset"]
            if options.get("siren_tone") in SIREN_TONES:
                hub.siren_tone = options["siren_tone"]
            duration = options.get("siren_duration")
            if type(duration) is int and 1 <= duration <= MAX_SIREN_SECONDS:
                hub.siren_duration = duration

    async def update(self, hub, key, option):
        # Commit before announcing a changed policy to callers.
        async with hub.sound_lock, self.lock:
            if key == "transport" and option == "cloud" and hub.siren_active:
                raise HomeAssistantError("Перед переходом на облако остановите сирену.")
            options = {
                "transport": hub.transport, "preset": hub.preset,
                "siren_tone": hub.siren_tone, "siren_duration": hub.siren_duration,
            }
            options[key] = option
            updated = {**self.saved, hub.did: options}
            await self.store.async_save(updated)
            self.saved = updated
            hub.transport = options["transport"]
            hub.preset = options["preset"]
            hub.siren_tone = options["siren_tone"]
            hub.siren_duration = options["siren_duration"]
            hub.dispatch_update("state", hub.values)


class HubEntity(Entity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, hub, key):
        self.hub = hub
        self.key = key
        self._attr_translation_key = f"saturn_{key}"
        self._attr_unique_id = f"{hub.did}_saturn_{key}"
        _, manufacturer, model = QUASAR_INFO["saturn"]
        device_info = hub.device.get("parameters", {}).get("device_info", {})
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.did)},
            name=hub.device["name"],
            manufacturer=manufacturer,
            model=model,
            sw_version=hub.version or device_info.get("sw_version"),
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.subscribe_update("state", self._changed))

    def _changed(self, values):
        self.async_write_ha_state()
