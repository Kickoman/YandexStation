"""User signals are fully checked before sending a single local command."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.yandex_station.button import HubSoundButton
from custom_components.yandex_station.core.hub_buzzer import Note, buzzer_command
from custom_components.yandex_station.core.hub_sequence import parse_sequence
from custom_components.yandex_station.hass.hub import HubPreferences
from custom_components.yandex_station.hass.hub_library import (
    LIBRARY_FILE, async_setup_hub_library, read_library,
)

from .test_hub_buzzer import connected


def test_compact_list_and_builtin_match():
    pattern = "659.255:120 +150 880:120"
    steps = [{"midi": 76, "ms": 120}, {"pause": 150}, {"hz": 880, "ms": 120}]
    assert parse_sequence(pattern) == parse_sequence(steps)
    hub = connected()
    hub.local._request = AsyncMock()
    asyncio.run(HubSoundButton(hub).async_play_hub_sequence(pattern=pattern))
    hub.local._request.assert_awaited_once_with(*hub.endpoint, buzzer_command("local-double"))
    hub.session.request.assert_not_awaited()
    assert hub.last_sound == {
        "result": "local_accepted", "sound": "sequence", "transport": "local",
    }


def test_repeats_accumulate_silence_between_cycles():
    pattern = "+50 220:5 +40 +60 3520:5 +100"
    assert parse_sequence(pattern).expand(2) == (
        Note(57, 5, 50), Note(105, 5, 100),
        Note(57, 5, 150), Note(105, 5, 100),
    )
    assert parse_sequence("440:5000").expand() == (Note(69, 5000),)
    assert len(parse_sequence("440:5").expand(20)) == 20


@pytest.mark.parametrize("data", [
    {}, {"pattern": ""}, {"pattern": " " * 1025}, {"pattern": "+10 +50"},
    {"pattern": "440:50", "sequence": []}, {"sound": "missing"},
    {"pattern": "219:10"}, {"pattern": "3521:10"}, {"pattern": "220:7"},
    {"pattern": "220:0"}, {"pattern": "midi69:100"}, {"pattern": "220:5 +1"},
    {"pattern": "440:2500 +5", "repeat": 2}, {"pattern": "220:2505", "repeat": 2},
    {"pattern": "440:5 " * 21}, {"pattern": "440:5 " * 65},
    {"pattern": "440:5", "repeat": True}, {"pattern": "440:5", "repeat": 1.0},
    {"pattern": "440:5", "repeat": 21}, {"pattern": "440:5", "repeat": 0},
    {"sequence": []}, {"sequence": ["440:10"]}, {"sequence": [None]},
    {"sequence": [{"midi": 69, "ms": 100, "hz": 440}]},
    {"sequence": [{"hz": 440, "ms": False}]},
    {"sequence": [{"hz": float("nan"), "ms": 10}]},
    {"sequence": [{"midi": 69.5, "ms": 10}]},
    {"sequence": [{"midi": 106, "ms": 10}]},
    {"sequence": [{"hz": 440, "ms": 50}, {"pause": -5}]},
])
def test_bad_input_never_reaches_hub(data):
    hub = connected()
    hub.local._request = AsyncMock()
    with pytest.raises(HomeAssistantError):
        asyncio.run(HubSoundButton(hub).async_play_hub_sequence(**data))
    hub.local._request.assert_not_awaited()
    hub.session.request.assert_not_awaited()


@pytest.mark.parametrize("reason", [
    "cloud", "offline", "shared", "no-token", "busy", "alarm", "timeout", "validate",
])
def test_priority_and_no_fallback(reason):
    hub = connected()
    hub.local.play = AsyncMock(side_effect=TimeoutError())
    hub.values["cloud"] = True
    if reason == "cloud":
        hub.transport = "cloud"
    if reason == "offline":
        hub.values["local"] = False
    if reason == "shared":
        hub.shared = True
    if reason == "no-token":
        hub.local.token = None
    hub.siren_active = reason == "alarm"
    hub.sending = reason == "busy"
    task = HubSoundButton(hub).async_play_hub_sequence(
        pattern="440:100 +100", repeat=3, validate_only=reason == "validate"
    )
    if reason == "validate":
        asyncio.run(task)
        assert not hub.last_sound
    else:
        with pytest.raises(HomeAssistantError):
            asyncio.run(task)
    assert hub.local.play.await_count == int(reason == "timeout")
    if reason == "timeout":
        assert hub.last_sound["result"] == "local_unconfirmed"
    hub.session.request.assert_not_awaited()


def test_bundled_examples_and_button():
    hub = connected()
    hub.local.play = AsyncMock()
    hub.library = read_library(Path(__file__).parents[1] / LIBRARY_FILE)
    hub.preset = "parcel"
    assert set(hub.library) == {"parcel", "reminder"}
    assert hub.button_sound in hub.preset_options
    button = HubSoundButton(hub)
    asyncio.run(button.async_press())
    hub.local.play.assert_awaited_once_with(*hub.endpoint, hub.library["parcel"].notes)
    assert hub.last_sound["sound"] == "parcel"
    asyncio.run(button.async_play_hub_sequence(sound="parcel", repeat=2))
    assert hub.local.play.await_args.args[-1] == (
        Note(76, 120), Note(81, 120, 150), Note(76, 120, 400), Note(81, 120, 150),
    )
    hub.transport = "cloud"
    assert hub.button_sound is None and "parcel" not in hub.preset_options
    with pytest.raises(HomeAssistantError):
        asyncio.run(button.async_press())
    hub.session.request.assert_not_awaited()


@pytest.mark.parametrize("bad", [
    "beep: '440:100'", "unknown: '440:100'", "A: '440:100'", "true: []",
    "a: '440:10'\na: '220:5'", "a: [{hz: 220, hz: 440, ms: 100}]",
    "a: !include secrets.yaml", "a: &a [*a]", "a: '440:11'", "a: [",
    "a: '440:10'\nb: '330:6000'", "[]", "a: " + "1" * 65536,
])
def test_bad_library(tmp_path, bad):
    path = tmp_path / LIBRARY_FILE
    path.write_text(bad)
    with pytest.raises(ValueError):
        read_library(path)


def test_reload_is_atomic_and_silent(monkeypatch, tmp_path):
    async def run():
        path = tmp_path / LIBRARY_FILE
        hub = connected()
        hub.local.play = AsyncMock()
        entry = Mock(unique_id="demo")
        hass = Mock(data={"yandex_station": {"demo": Mock(hubs={"1": hub})}})
        hass.config.path.return_value = path
        hass.config_entries.async_entries.return_value = [entry]
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, arg: func(arg))
        module = "custom_components.yandex_station.hass.hub_library"
        store = Mock(async_load=AsyncMock(return_value=None))
        monkeypatch.setattr(module + ".Store", Mock(return_value=store))
        register = Mock()
        monkeypatch.setattr(module + ".async_register_admin_service", register)
        await async_setup_hub_library(hass)
        hub.library = hass.data["yandex_station"]["hub_library"]
        assert not hub.library
        reload = register.call_args.args[3]
        path.write_text("parcel: '440:100'")
        await reload(None)
        assert "parcel" in hub.preset_options
        path.write_text("parcel: '500:100'\nbad: '500:1'")
        with pytest.raises(HomeAssistantError):
            await reload(None)
        assert hub.library["parcel"].notes == (Note(69, 100),)
        path.unlink()
        await reload(None)
        assert not hub.library
        store = Mock(async_load=AsyncMock(return_value={hub.did: {"preset": "parcel"}}))
        monkeypatch.setattr("custom_components.yandex_station.hass.hub.Store", Mock(return_value=store))
        await HubPreferences(hass, entry).load([hub])
        assert hub.preset == "parcel" and hub.button_sound is None
        with pytest.raises(HomeAssistantError):
            await HubSoundButton(hub).async_press()
        hub.local.play.assert_not_awaited()
        hub.session.request.assert_not_awaited()

    asyncio.run(run())
