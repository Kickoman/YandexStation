"""Per-hub policy, settings and service behaviour without hardware."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.yandex_station.button import HubSoundButton
from custom_components.yandex_station.core.hub import (
    CLOUD_EQUIVALENTS, PRESETS, TRANSPORTS, HubSoundError,
)
from custom_components.yandex_station.hass.hub import HubPreferences
from custom_components.yandex_station.select import HubSetting
from custom_components.yandex_station.sensor import HubSoundResult

from .test_hub_buzzer import connected
from .test_hub_sound import make_hub, response


@pytest.mark.parametrize("preset,wire", CLOUD_EQUIVALENTS.items())
def test_auto_uses_cloud_only_on_known_disconnect(preset, wire):
    hub = make_hub()
    hub.preset = preset
    button = HubSoundButton(hub)
    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_press())
    hub.session.request.assert_not_awaited()
    assert HubSoundResult(hub).native_value == "not_sent"

    hub.values["local"] = False
    hub.session.request.return_value = response()
    asyncio.run(button.async_press())
    hub.session.request.assert_awaited_once()
    assert hub.last_sound == {
        "result": "cloud_accepted", "transport": "cloud", "sound": wire,
    }


@pytest.mark.parametrize("preset", PRESETS)
def test_auto_prefers_local(preset):
    hub = connected()
    hub.values["cloud"] = True
    hub.local.play = AsyncMock()
    asyncio.run(hub.signal(preset))
    hub.local.play.assert_awaited_once_with(*hub.endpoint, PRESETS[preset])
    hub.session.request.assert_not_awaited()
    assert hub.last_sound["result"] == "local_accepted"


@pytest.mark.parametrize("preset,mode", [
    ("door_open", "auto"), ("alert", "auto"), ("local-double", "auto"),
    ("notification-1", "local"), ("local-beep", "cloud"), ("pulse", "cloud"),
    ("beep", "local"), ("no-such-sound", "auto"), ("beep", "invalid"),
])
def test_incompatible_requests_do_not_send(preset, mode):
    hub = make_hub()
    hub.values["local"] = False
    hub.transport = mode
    hub.local.play = AsyncMock()
    with pytest.raises(HubSoundError):
        asyncio.run(hub.signal(preset))
    hub.local.play.assert_not_awaited()
    hub.session.request.assert_not_awaited()
    assert hub.last_sound["result"] == "not_sent"


def test_timeout_never_switches_to_cloud():
    hub = connected()
    hub.values["cloud"] = True
    hub.local.play = AsyncMock(side_effect=TimeoutError("secret"))
    with pytest.raises(HubSoundError):
        asyncio.run(hub.signal("double"))
    hub.local.play.assert_awaited_once()
    hub.session.request.assert_not_awaited()
    assert hub.last_sound == {
        "transport": "local", "sound": "local-double", "result": "local_unconfirmed",
    }


def test_override_is_ephemeral():
    hub = connected()
    hub.transport = "local"
    hub.preset = "door_open"
    hub.values["cloud"] = True
    hub.session.request.return_value = response()
    asyncio.run(hub.signal("doorbell", "cloud"))
    hub.session.request.assert_awaited_once()
    assert hub.last_sound["sound"] == "ring-2"
    assert (hub.transport, hub.preset) == ("local", "door_open")


def test_saved_settings_independent_of_entity_names(monkeypatch):
    async def run():
        store = Mock(async_load=AsyncMock(return_value=None), async_save=AsyncMock())
        monkeypatch.setattr("custom_components.yandex_station.hass.hub.Store", Mock(return_value=store))
        settings = HubPreferences(None, Mock())
        first, second = connected(), connected()
        second.did = "second"
        await settings.load([first, second])
        mode = HubSetting(first, settings, "transport")
        sound = HubSetting(first, settings, "preset")
        await sound.async_select_option("door_close")
        await mode.async_select_option("cloud")
        assert sound.current_option == "beep"
        assert set(sound.options) == set(CLOUD_EQUIVALENTS)
        with pytest.raises(HomeAssistantError):
            await sound.async_select_option("alert")
        await mode.async_select_option("local")
        assert sound.current_option == "door_close"
        await settings.update(second, "preset", "low")
        store.async_load.return_value = store.async_save.call_args.args[0]
        restored = connected()
        await HubPreferences(None, Mock()).load([restored, second])
        assert (restored.transport, restored.preset) == ("local", "door_close")
        assert (second.transport, second.preset) == ("auto", "low")
        store.async_save.side_effect = OSError()
        with pytest.raises(OSError):
            await mode.async_select_option("cloud")
        assert mode.current_option == "local"
        first.session.request.assert_not_awaited()

    asyncio.run(run())


def test_menu_translations():
    component = Path(__file__).parents[1] / "custom_components/yandex_station"
    texts = json.loads((component / "translations/en.json").read_text())["entity"]
    assert set(texts["select"]["saturn_transport"]["state"]) == set(TRANSPORTS)
    assert texts["select"]["saturn_preset"]["state"].keys() == PRESETS.keys()
    assert set(texts["sensor"]["saturn_sound_result"]["state"]) == set(HubSoundResult(connected()).options)
