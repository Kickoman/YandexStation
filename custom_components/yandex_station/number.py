import logging

from homeassistant.components.number import NumberEntity
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import HomeAssistantError

from .core.const import DOMAIN
from .core.hub_buzzer import MAX_SIREN_SECONDS
from .hass.hub import HubEntity
from .core.entity import YandexCustomEntity, extract_instance
from .hass import hass_utils

_LOGGER = logging.getLogger(__name__)

INCLUDE_CAPABILITIES = ("devices.capabilities.range",)

UNITS = {"unit.temperature.celsius": UnitOfTemperature.CELSIUS}


async def async_setup_entry(hass, entry, async_add_entities):
    quasar = hass.data[DOMAIN][entry.unique_id]
    entities = [
        HubSirenDuration(hub, quasar.hub_preferences)
        for hub in quasar.hubs.values() if hub.has_buzzer and hub.local_enabled
    ]

    for quasar, device, config in hass_utils.incluce_devices(hass, entry):
        if instances := config.get("capabilities"):
            for instance in device["capabilities"]:
                if instance["type"] not in INCLUDE_CAPABILITIES:
                    continue
                if extract_instance(instance) in instances:
                    entities.append(YandexCustomNumber(quasar, device, instance))

    async_add_entities(entities)


# noinspection PyAbstractClass
class YandexCustomNumber(NumberEntity, YandexCustomEntity):
    def internal_init(self, capabilities: dict, properties: dict):
        if item := capabilities.get(self.instance):
            if range_ := item.get("range"):
                self._attr_native_max_value = range_["max"]
                self._attr_native_min_value = range_["min"]
                self._attr_native_step = range_["precision"]
            self._attr_native_unit_of_measurement = UNITS.get(item["unit"])

    def internal_update(self, capabilities: dict, properties: dict):
        if self.instance in capabilities:
            self._attr_native_value = capabilities[self.instance]

    async def async_set_native_value(self, value: float) -> None:
        await self.device_action(self.instance, value)


class HubSirenDuration(HubEntity, NumberEntity):
    """Default run time. Changes affect the next activation."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 1
    _attr_native_max_value = MAX_SIREN_SECONDS
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_icon = "mdi:timer-outline"

    def __init__(self, hub, preferences):
        super().__init__(hub, "siren_duration")
        self.preferences = preferences

    @property
    def native_value(self):
        return self.hub.siren_duration

    async def async_set_native_value(self, value):
        if not 1 <= value <= MAX_SIREN_SECONDS or int(value) != value:
            raise HomeAssistantError("Укажите целое число секунд от 1 до 300.")
        await self.preferences.update(self.hub, "siren_duration", int(value))
