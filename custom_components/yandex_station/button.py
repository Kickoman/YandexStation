import voluptuous as vol
from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform, entity_registry

from .core.const import DOMAIN
from .core.entity import YandexCustomEntity, YandexEntity, extract_instance
from .core.hub import HUB_SOUNDS, PRESETS, TRANSPORTS, HubSoundError
from .core.hub_buzzer import LOCAL_SOUNDS
from .core.yandex_quasar import YandexQuasar
from .hass import hass_utils
from .hass.hub import HubEntity

INCLUDE_CAPABILITIES = ("devices.capabilities.custom.button",)


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [
        HubSoundButton(hub)
        for hub in hass.data[DOMAIN][entry.unique_id].hubs.values()
        if hub.has_buzzer
    ]
    if entities:
        platform = entity_platform.async_get_current_platform()
        platform.async_register_entity_service(
            "play_hub_sound",
            {
                vol.Optional("sound"): vol.In((*PRESETS, *LOCAL_SOUNDS, *HUB_SOUNDS)),
                vol.Optional("transport"): vol.In(TRANSPORTS),
            },
            "async_play_hub_sound",
            entity_device_classes=[ButtonDeviceClass.IDENTIFY],
        )

        # Retire only the former shortcut belonging to this config entry.
        registry = entity_registry.async_get(hass)
        for button in entities:
            uid = f"{button.hub.did}_saturn_local_double"
            old = registry.async_get_entity_id("button", DOMAIN, uid)
            if old and registry.async_get(old).config_entry_id == entry.entry_id:
                registry.async_remove(old)

    for quasar, device, config in hass_utils.incluce_devices(hass, entry):
        # get on_off capability from intercom
        if device["type"] == "devices.types.openable.intercom":
            for instance in device["capabilities"]:
                if instance["type"] == "devices.capabilities.on_off":
                    entities.append(YandexCustomButton(quasar, device, instance))

        if device["type"] == "devices.types.camera.yandex.mike":
            entities.append(YandexCameraButton(quasar, device, "down"))
            entities.append(YandexCameraButton(quasar, device, "up"))
            entities.append(YandexCameraButton(quasar, device, "left"))
            entities.append(YandexCameraButton(quasar, device, "right"))

        if instances := config.get("capabilities"):
            for instance in device["capabilities"]:
                if instance["type"] not in INCLUDE_CAPABILITIES:
                    continue
                if extract_instance(instance) in instances:
                    entities.append(YandexCustomButton(quasar, device, instance))

    async_add_entities(entities)


# noinspection PyAbstractClass
class YandexCustomButton(ButtonEntity, YandexCustomEntity):
    async def async_press(self) -> None:
        await self.device_action(self.instance, True)


class YandexCameraButton(ButtonEntity, YandexEntity):
    def __init__(self, quasar: YandexQuasar, device: dict, direction: str):
        super().__init__(quasar, device)
        self._attr_name += " " + direction
        self._attr_unique_id += " " + direction

        if direction == "left":
            self.instance = "camera_pan"
            self.value = -1
        elif direction == "right":
            self.instance = "camera_pan"
            self.value = 1
        elif direction == "down":
            self.instance = "camera_tilt"
            self.value = -1
        elif direction == "up":
            self.instance = "camera_tilt"
            self.value = 1

    async def async_press(self) -> None:
        await self.device_action(self.instance, self.value, relative=True)


class HubSoundButton(HubEntity, ButtonEntity):
    """One configurable signal button and a per-call override."""

    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_icon = "mdi:bell-ring-outline"
    _attr_entity_category = None

    def __init__(self, hub):
        super().__init__(hub, "notification")

    async def async_press(self):
        await self.async_play_hub_sound()

    async def async_play_hub_sound(self, sound=None, transport=None):
        try:
            await self.hub.signal(sound, transport)
        except HubSoundError as exc:
            raise HomeAssistantError(f"{self.hub.device['name']}. {exc}") from exc
