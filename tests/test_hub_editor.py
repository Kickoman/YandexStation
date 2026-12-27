"""Editor persistence, stable IDs, guarded mutations and wire compatibility."""

import asyncio
from unittest.mock import AsyncMock, Mock

from homeassistant.exceptions import HomeAssistantError, Unauthorized
import pytest

from custom_components.yandex_station.button import HubSoundButton
from custom_components.yandex_station.core.hub_buzzer import LOCAL_SOUNDS, Note
from custom_components.yandex_station.core.hub_sequence import parse_sequence
from custom_components.yandex_station.hass.hub_library import HubLibrary, compile_sound
from custom_components.yandex_station.hass.hub_panel import as_steps, change_sound, list_sounds

from .test_hub_buzzer import connected


RECORD = {
    "name": "Уведомление",
    "steps": [{"hz": 660, "ms": 120}, {"pause": 50}, {"midi": 81, "ms": 80}, {"pause": 400}],
    "repeat": 2,
}


def editor(monkeypatch, tmp_path):
    store = Mock(async_load=AsyncMock(return_value=None), async_save=AsyncMock())
    monkeypatch.setattr("custom_components.yandex_station.hass.hub_library.Store", Mock(return_value=store))
    hass = Mock(data={"yandex_station": {}})
    hass.config_entries.async_entries.return_value = []
    hass.async_add_executor_job = AsyncMock(side_effect=lambda func, arg: func(arg))
    hass.config.path.return_value = tmp_path / "sounds.yaml"
    return HubLibrary(hass)


def test_save_restores_name_steps_and_repeats(monkeypatch, tmp_path):
    async def run():
        lib = editor(monkeypatch, tmp_path)
        await lib.load()
        hub = connected()
        hub.library = lib.sounds
        hub.local.play = AsyncMock()
        await lib.change("create", "parcel", lib.revision, RECORD)
        assert "parcel" in hub.preset_options and not hub.local.play.await_count
        await lib.change("update", "parcel", lib.revision, dict(RECORD, name="Посылка"))
        hub.preset = "parcel"
        await HubSoundButton(hub).async_press()
        hub.local.play.assert_awaited_once_with(*hub.endpoint, (
            Note(76,120), Note(81,80,50), Note(76,120,400), Note(81,80,50),
        ))
        hub.session.request.assert_not_awaited()
        lib.store.async_load.return_value = lib.store.async_save.call_args.args[0]
        restored = HubLibrary(lib.hass)
        await restored.load()
        assert restored.records["parcel"]["name"] == "Посылка"
        assert restored.sounds == lib.sounds
        await lib.change("delete", "parcel", lib.revision)
        assert "parcel" not in hub.preset_options
        with pytest.raises(HomeAssistantError):
            await HubSoundButton(hub).async_press()
        assert hub.local.play.await_count == 1

    asyncio.run(run())


def test_changes_are_atomic_and_revision_checked(monkeypatch, tmp_path):
    async def run():
        lib = editor(monkeypatch, tmp_path)
        path = lib.hass.config.path.return_value
        path.write_text("parcel: '440:100'")
        await lib.reload_yaml()
        previous = lib.revision
        await lib.change("create", "notice", previous, RECORD)
        for action, key, revision in [
            ("delete", "notice", previous), ("update", "missing", lib.revision),
            ("create", "notice", lib.revision), ("create", "beep", lib.revision),
            ("create", "parcel", lib.revision), ("delete", "parcel", lib.revision),
            ("create", "../key", lib.revision), ("create", "unknown", lib.revision),
        ]:
            with pytest.raises(ValueError):
                await lib.change(action, key, revision, RECORD)
        lib.store.async_save.assert_awaited_once()
        revision = lib.revision
        path.write_text("notice: '440:100'")
        with pytest.raises(HomeAssistantError):
            await lib.reload_yaml()
        assert set(lib.sounds) == {"parcel", "notice"}
        lib.store.async_save.side_effect = OSError()
        with pytest.raises(OSError):
            await lib.change("delete", "notice", revision)
        assert lib.records == {"notice": RECORD}
        assert revision == lib.revision and "notice" in lib.sounds

    asyncio.run(run())


def test_corrupt_storage_is_not_overwritten(monkeypatch, tmp_path):
    async def run():
        lib = editor(monkeypatch, tmp_path)
        lib.store.async_load.return_value = {"partial": {}}
        await lib.load()
        assert lib.read_only
        with pytest.raises(ValueError):
            await lib.change("create", "notice", lib.revision, RECORD)
        lib.store.async_save.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("record", [
    {}, None, dict(RECORD, name=" "), dict(RECORD, name="x"*81),
    dict(RECORD, repeat=True), dict(RECORD, repeat=22), dict(RECORD, extra=True),
    dict(RECORD, steps=[{"hz": 440, "ms": 2600}]), dict(RECORD, steps="440:100"),
    dict(RECORD, steps=[{"midi": 56, "ms": 100}]),
])
def test_invalid_record(record):
    with pytest.raises(ValueError):
        compile_sound(record)


def test_editor_presets_are_lossless():
    from custom_components.yandex_station.core.hub_sequence import Sequence

    for notes in LOCAL_SOUNDS.values():
        assert parse_sequence(as_steps(Sequence(notes, 0))).expand() == notes


@pytest.mark.parametrize("command", [list_sounds, change_sound])
def test_admin_only(command):
    connection = Mock()
    connection.user.is_admin = False
    with pytest.raises(Unauthorized):
        command(Mock(), connection, {})
    connection.send_result.assert_not_called()
