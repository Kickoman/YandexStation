import voluptuous as vol
from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform

from .core.const import CONF_HUB_MATTER_SOUNDS, DATA_CONFIG, DOMAIN
from .core.entity import YandexCustomEntity, YandexEntity, extract_instance
from .core.hub import HUB_SOUNDS, HubSoundError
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
                vol.Required("sound"): vol.In(HUB_SOUNDS),
                vol.Optional("transport", default="cloud"): vol.In(("cloud", "matter")),
            },
            "async_play_hub_sound",
            entity_device_classes=[ButtonDeviceClass.IDENTIFY],
        )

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
    """A fixed notification for locating the hub, plus an explicit sound action."""

    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_icon = "mdi:bell-ring-outline"
    _attr_entity_category = None

    def __init__(self, hub):
        super().__init__(hub, "notification")

    async def async_press(self):
        await self.async_play_hub_sound("notification-1")

    async def async_play_hub_sound(self, sound, transport="cloud"):
        if transport == "matter":
            await self._press_matter_helper(sound)
            return
        if transport != "cloud":
            raise HomeAssistantError("Неизвестный способ подачи сигнала.")
        try:
            await self.hub.play_sound(sound)
        except HubSoundError as exc:
            raise HomeAssistantError(f"{self.hub.device['name']}. {exc}") from exc

    async def _press_matter_helper(self, sound):
        # Resolve only an administrator-configured helper for this HA device.
        # Pressing the helper confirms dispatch, not playback by the hub.
        config = self.hass.data[DOMAIN][DATA_CONFIG]
        routes = config.get(CONF_HUB_MATTER_SOUNDS, {})
        device_id = self.registry_entry.device_id if self.registry_entry else None
        helper = routes.get(device_id, {}).get(sound)
        if not helper:
            raise HomeAssistantError(
                f"{self.hub.device['name']}. Для звука {sound} нет сценария Matter."
            )
        state = self.hass.states.get(helper)
        if state is None or state.state == "unavailable":
            raise HomeAssistantError(f"Недоступна кнопка Matter {helper}.")
        await self.hass.services.async_call(
            "input_button",
            "press",
            {"entity_id": helper},
            blocking=True,
            context=self._context,
        )
