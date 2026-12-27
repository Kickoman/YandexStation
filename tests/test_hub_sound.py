"""One-shot hub sounds, tested without any real device requests."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from homeassistant.exceptions import HomeAssistantError

from custom_components.yandex_station.button import HubSoundButton
from custom_components.yandex_station.core.hub import (
    BUZZER,
    HUB_SOUNDS,
    PLAY_SOUND,
    HubSoundError,
    SaturnHub,
)
from custom_components.yandex_station.core.yandex_quasar import YandexQuasar

from .test_hub import device


def response(device_id="iot-id", capability=BUZZER, status="DONE"):
    result = {
        "type": capability,
        "state": {"action_result": {"status": status}},
    }
    data = {
        "status": "ok",
        "devices": [{"id": device_id, "capabilities": [result]}],
    }
    return SimpleNamespace(json=AsyncMock(return_value=data))


def make_hub(shared=False, buzzer=True):
    data = device(shared)
    if buzzer:
        data["capabilities"].append({
            "type": BUZZER,
            "parameters": {"instance": PLAY_SOUND},
            "retrievable": False,
            "reportable": False,
        })
    session = SimpleNamespace(request=AsyncMock(return_value=response()))
    return SaturnHub(YandexQuasar(session), data)


def test_service_selector_matches_known_sounds():
    path = Path(__file__).parents[1] / "custom_components/yandex_station/services.yaml"
    service = yaml.safe_load(path.read_text())["play_hub_sound"]
    field = service["fields"]["sound"]
    assert field["required"]
    choices = field["selector"]["select"]["options"]
    assert {item["value"]: item["label"] for item in choices} == HUB_SOUNDS


@pytest.mark.parametrize("sound", HUB_SOUNDS)
def test_sound_schema_and_target(sound):
    hub = make_hub()
    asyncio.run(HubSoundButton(hub).async_play_hub_sound(sound))
    hub.session.request.assert_awaited_once_with(
        "post",
        "https://iot.quasar.yandex.ru/m/user/devices/iot-id/actions",
        json={"actions": [{
            "type": "devices.capabilities.buzzer",
            "state": {
                "instance": "buzzer_sound_play",
                "value": {"sound": sound, "sound_name": HUB_SOUNDS[sound]},
            },
        }]},
        retry=0,
        allow_redirects=False,
        timeout=8,
    )


def test_button_never_defaults_to_alarm():
    hub = make_hub(shared=True)
    button = HubSoundButton(hub)
    hub.play_sound = AsyncMock()
    asyncio.run(button.async_press())
    hub.play_sound.assert_awaited_once_with("notification-1")


@pytest.mark.parametrize("mode", ["offline", "missing", "unknown", "busy"])
def test_invalid_action_is_not_sent(mode):
    hub = make_hub(buzzer=mode != "missing")
    if mode == "offline":
        hub.cloud_update({"state": "offline"})
    hub.sending = mode == "busy"
    with pytest.raises(HubSoundError):
        asyncio.run(hub.play_sound("invalid" if mode == "unknown" else "alarm-1"))
    hub.session.request.assert_not_awaited()


@pytest.mark.parametrize(
    "reply",
    [
        response(device_id="other"),
        response(capability="devices.capabilities.on_off"),
        response(status="ERROR"),
        response(status="PENDING"),
        SimpleNamespace(json=AsyncMock(return_value={"status": "error"})),
        SimpleNamespace(json=AsyncMock(return_value={"status": "ok"})),
        SimpleNamespace(json=AsyncMock(side_effect=ValueError("private"))),
        TimeoutError("private"),
    ],
)
def test_unconfirmed_action_never_retries(reply):
    hub = make_hub()
    hub.session.request.side_effect = [reply]
    with pytest.raises(HomeAssistantError) as exc:
        asyncio.run(HubSoundButton(hub).async_press())
    assert "private" not in str(exc.value)
    assert not hub.sending
    hub.session.request.assert_awaited_once()


def test_cancellation_releases_guard():
    async def run():
        hub = make_hub()
        started = asyncio.Event()

        async def hold(*args, **kwargs):
            started.set()
            await asyncio.Future()

        hub.session.request.side_effect = hold
        first = asyncio.create_task(hub.play_sound("notification-1"))
        await started.wait()
        with pytest.raises(HubSoundError):
            await hub.play_sound("alarm-1")
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert not hub.sending
        hub.session.request.assert_awaited_once()

    asyncio.run(run())


def test_matter_route_uses_only_configured_helper_even_if_cloud_offline():
    hub = make_hub()
    hub.cloud_update({"state": "offline"})
    button = HubSoundButton(hub)
    button.registry_entry = SimpleNamespace(device_id="main")
    press = AsyncMock()
    button.hass = SimpleNamespace(
        data={"yandex_station": {"config": {"hub_matter_sounds": {
            "main": {"notification-1": "input_button.saturn_chime"},
            "other": {"alarm-1": "input_button.saturn_alarm"},
        }}}},
        states=SimpleNamespace(get=lambda key: SimpleNamespace(state="unknown")),
        services=SimpleNamespace(async_call=press),
    )
    asyncio.run(button.async_play_hub_sound("notification-1", transport="matter"))
    press.assert_awaited_once_with(
        "input_button", "press", {"entity_id": "input_button.saturn_chime"},
        blocking=True, context=button._context,
    )
    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_play_hub_sound("alarm-1", transport="matter"))
    button.hass.states.get = lambda key: None
    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_play_hub_sound("notification-1", transport="matter"))
    assert press.await_count == 1
    hub.session.request.assert_not_awaited()


def test_matter_configuration_rejects_non_button_entities():
    import voluptuous as vol
    from custom_components.yandex_station import CONFIG_SCHEMA

    route = {"notification-1": "input_button.saturn_chime"}
    config = {"yandex_station": {"hub_matter_sounds": {"main": route}}}
    CONFIG_SCHEMA(config)
    route["notification-1"] = "switch.unrelated"
    with pytest.raises(vol.Invalid):
        CONFIG_SCHEMA(config)
