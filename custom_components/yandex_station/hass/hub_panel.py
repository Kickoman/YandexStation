"""Admin panel and library API for owned Saturn hubs."""

import asyncio
from pathlib import Path

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

try:
    import probatio as vol
except ImportError:
    import voluptuous as vol

from ..core.const import DOMAIN
from ..core.hub import PRESETS
from ..core.hub_buzzer import LOCAL_SOUNDS
from ..core.hub_sequence import Sequence

PANEL = "yandex-hub-sounds"
MODULE = "/yandex_station_static/hub-sound-editor.js"
WS_TYPE = f"{DOMAIN}/hub_sounds"


def as_steps(source):
    steps = []
    for note in source.notes:
        if note.gap_ms:
            steps.append({"pause": note.gap_ms})
        steps.append({"midi": note.pitch, "ms": note.duration_ms})
    if source.trailing_ms:
        steps.append({"pause": source.trailing_ms})
    return steps


def snapshot(hass):
    data = hass.data[DOMAIN]
    library = data["sound_editor"]
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    hubs = []
    for group in data["hub_panels"].values():
        for hub, device_id in group:
            device = devices.async_get(device_id)
            if device is None:
                continue
            entity_id = entities.async_get_entity_id(
                "button", DOMAIN, f"{hub.did}_saturn_notification"
            )
            hubs.append({
                "id": device_id,
                "name": device.name_by_user or device.name or hub.device["name"],
                "button": entity_id,
                "transport": entities.async_get_entity_id(
                    "select", DOMAIN, f"{hub.did}_saturn_transport"
                ),
                "connection": entities.async_get_entity_id(
                    "binary_sensor", DOMAIN, f"{hub.did}_saturn_local"
                ),
                "siren": entities.async_get_entity_id(
                    "siren", DOMAIN, f"{hub.did}_saturn_siren"
                ),
            })
    return {
        "revision": library.revision,
        "read_only": library.read_only,
        "hubs": hubs,
        "builtins": {
            key: as_steps(Sequence(LOCAL_SOUNDS[wire], 0)) for key, wire in PRESETS.items()
        },
        "yaml": {key: as_steps(sound) for key, sound in library.yaml.items()},
        "saved": library.records,
    }


@websocket_api.websocket_command({vol.Required("type"): WS_TYPE + "/list"})
@websocket_api.require_admin
@callback
def list_sounds(hass, connection, msg):
    connection.send_result(msg["id"], snapshot(hass))


@websocket_api.websocket_command({
    vol.Required("type"): WS_TYPE + "/change",
    vol.Required("action"): vol.In(("create", "update", "delete")),
    vol.Required("key"): str,
    vol.Required("revision"): str,
    vol.Optional("record"): dict,
})
@websocket_api.require_admin
@websocket_api.async_response
async def change_sound(hass, connection, msg):
    data = hass.data[DOMAIN]
    if not data["hub_panels"]:
        connection.send_error(msg["id"], "unavailable", "Нет доступных хабов.")
        return
    try:
        await data["sound_editor"].change(
            msg["action"], msg["key"], msg["revision"], msg.get("record")
        )
    except ValueError as exc:
        connection.send_error(msg["id"], "invalid_sound", str(exc))
        return
    connection.send_result(msg["id"], snapshot(hass))


async def async_attach_panel(hass, entry, hubs):
    if "frontend" not in hass.config.components:
        return
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    group = []
    for hub in hubs:
        if not (hub.has_buzzer and hub.local_enabled):
            continue
        entity_id = entities.async_get_entity_id("button", DOMAIN, f"{hub.did}_saturn_notification")
        button = entities.async_get(entity_id) if entity_id else None
        if button and button.device_id and button.config_entry_id == entry.entry_id:
            group.append((hub, button.device_id))
    if not group:
        return

    data = hass.data[DOMAIN]
    async with data.setdefault("hub_panel_lock", asyncio.Lock()):
        if "hub_panels" not in data:
            module = Path(__file__).parents[1] / "frontend" / "hub-sound-editor.js"
            await hass.http.async_register_static_paths([StaticPathConfig(MODULE, str(module), False)])
            websocket_api.async_register_command(hass, list_sounds)
            websocket_api.async_register_command(hass, change_sound)
            data["hub_panels"] = {}
        panels = data["hub_panels"]
        if not panels:
            await panel_custom.async_register_panel(
                hass, PANEL, PANEL, module_url=MODULE, require_admin=True,
                sidebar_title="Звуки хаба", sidebar_icon="mdi:waveform",
            )
        panels[entry.entry_id] = group
        for _, device_id in group:
            devices.async_update_device(
                device_id, configuration_url=f"homeassistant://{PANEL}?hub={device_id}"
            )

    @callback
    def detach():
        panels.pop(entry.entry_id, None)
        if not panels:
            frontend.async_remove_panel(hass, PANEL)

    entry.async_on_unload(detach)
