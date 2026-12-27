from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .core.const import DOMAIN
from .core.quasar_info import is_hub
from .core.yandex_quasar import YandexQuasar
from .hass import hass_utils


def _device_diagnostics(device, quasar):
    if not is_hub(device):
        return device
    # Raw Saturn data may include pairing PINs and hardware identifiers.
    hub = quasar.hubs.get(device["quasar_info"]["device_id"])
    return {
        "type": device["type"],
        "platform": "saturn",
        "shared": bool(device.get("sharing_info")),
        "capabilities": [cap["type"] for cap in device.get("capabilities", [])],
        "values": dict(hub.values) if hub else {},
        "local_version": hub.version if hub else None,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
):
    quasar: YandexQuasar = hass.data[DOMAIN][config_entry.unique_id]

    info = get_diagnostics(hass, config_entry)
    info["device"] = [_device_diagnostics(d, quasar) for d in quasar.devices]
    return info


async def async_get_device_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry, device: DeviceEntry
):
    did = next(did for _, did in device.identifiers)

    quasar: YandexQuasar = hass.data[DOMAIN][config_entry.unique_id]
    device = next(
        device
        for device in quasar.devices
        if device["id"] == did or device.get("quasar_info", {}).get("device_id") == did
    )

    if is_hub(device):
        return {"device": _device_diagnostics(device, quasar)}

    info = get_diagnostics(hass, config_entry)
    info["device"] = device
    return info


def get_diagnostics(hass: HomeAssistant, config_entry: ConfigEntry) -> dict:
    try:
        errors = [
            entry.to_dict()
            for key, entry in hass.data["system_log"].records.items()
            if DOMAIN in str(key)
        ]
    except Exception as e:
        errors = repr(e)

    include = [
        device["id"] for _, device, _ in hass_utils.incluce_devices(hass, config_entry)
        if not is_hub(device)
    ]

    return {"errors": errors, "include": include}
