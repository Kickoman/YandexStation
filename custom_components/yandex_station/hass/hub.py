"""Home Assistant registry and lifecycle for Yandex hubs."""

from datetime import timedelta

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo, Entity
from homeassistant.helpers.event import async_track_time_interval

from ..core.const import DOMAIN
from ..core.hub import SaturnHub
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
        hub.start(discovery, hass.async_create_task)
        entry.async_on_unload(hub.stop)
        entry.async_on_unload(
            async_track_time_interval(hass, _timer(hub), timedelta(minutes=2))
        )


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
            suggested_area=hub.device.get("room_name"),
            sw_version=hub.version or device_info.get("sw_version"),
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.subscribe_update("state", self._changed))

    def _changed(self, values):
        self.async_write_ha_state()
