"""Finite local alarm playback and lifecycle, with no network or sound."""

import asyncio
import base64
from unittest.mock import AsyncMock, Mock

from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.yandex_station.core.hub import HubSoundError
from custom_components.yandex_station.core.hub_buzzer import (
    SIREN_TONES, encode_midi, siren_command,
)
from custom_components.yandex_station.number import HubSirenDuration
from custom_components.yandex_station.siren import HubSiren

from .test_hub_buzzer import connected


def alarm():
    hub = connected()
    hub.local.siren = AsyncMock()
    entity = HubSiren(hub)
    entity.hass = Mock()
    entity.hass.async_create_background_task = lambda coro, name: asyncio.create_task(coro)
    return entity


def events(entity):
    return [call.args[2] for call in entity.hub.local.siren.await_args_list]


def test_stop_matches_verified_silent_packet():
    # Firmware 0.380.1.18, MIDI 69 velocity 0, explicit Note Off after 50 ms.
    expected = bytes.fromhex(
        "4d546864 00000006 0000 0001 0064 4d54726b 00000013 "
        "00ff510307a120 00904500 0a804500 00ff2f00"
    )
    packet = base64.b64decode(siren_command(None)["data"])
    assert expected in packet
    assert len(packet) == 96


@pytest.mark.parametrize("tone", SIREN_TONES)
def test_no_fragment_can_run_indefinitely(tone):
    notes = SIREN_TONES[tone]
    assert 0 < sum(note.duration_ms + note.gap_ms for note in notes) <= 1000
    assert encode_midi(notes) in base64.b64decode(siren_command(tone)["data"])


@pytest.mark.parametrize("kwargs", [
    {"duration": 0}, {"duration": -1}, {"duration": 301}, {"duration": 0.5},
    {"duration": True}, {"tone": "alarm-1"}, {"tone": "unknown"},
])
def test_invalid_alarm_does_not_send(kwargs):
    entity = alarm()
    with pytest.raises(HomeAssistantError):
        asyncio.run(entity.async_turn_on(**kwargs))
    assert not events(entity) and not entity.is_on


@pytest.mark.parametrize("mode", ["offline", "cloud", "shared", "missing-token"])
def test_only_authenticated_local_hubs(mode):
    entity = alarm()
    hub = entity.hub
    if mode == "offline":
        hub.values["local"] = False
    if mode == "cloud":
        hub.transport = "cloud"
    if mode == "shared":
        hub.shared = True
    if mode == "missing-token":
        hub.local.token = None
    assert not entity.available
    with pytest.raises(HomeAssistantError):
        asyncio.run(entity.async_turn_on())
    hub.session.request.assert_not_awaited()
    assert not events(entity)


def test_defaults_overrides_priority_and_stop():
    async def run():
        entity = alarm()
        hub = entity.hub
        assert not entity.is_on and entity.available
        assert hub.siren_tone == "alert" and hub.siren_duration == 10
        await entity.async_turn_on(tone="beep", duration=300)
        original = entity._task
        assert entity.is_on and entity.extra_state_attributes == {"tone": "beep", "duration": 300}
        assert hub.siren_tone == "alert" and hub.siren_duration == 10
        await entity.async_turn_on()
        assert entity._task is original
        for sound in ("double", "local-beep", "notification-1"):
            with pytest.raises(HubSoundError):
                await hub.signal(sound)
        await entity.async_turn_off()
        await entity.async_turn_off()
        await asyncio.sleep(0)
        assert not entity.is_on and original.done()
        assert events(entity) == ["beep", None]
        hub.session.request.assert_not_awaited()
        hub.local.play = AsyncMock()
        await hub.signal("double")
        hub.local.play.assert_awaited_once()

    asyncio.run(run())


def test_complete_bounded_run():
    async def run():
        entity = alarm()
        await entity.async_turn_on(tone="steady", duration=2)
        await entity._task
        assert not entity.is_on and not entity._task
        assert events(entity) == ["steady", "steady"]

    asyncio.run(run())


def test_loss_of_acknowledgement_stops_renewal():
    async def run():
        entity = alarm()
        entity.hub.local.siren.side_effect = [None, TimeoutError()]
        await entity.async_turn_on()
        await entity._task
        assert events(entity) == ["alert", "alert"]
        assert not entity.hub.siren_active and entity.is_on is None
        assert entity.hub.last_sound["result"] == "local_unconfirmed"
        entity.hub.session.request.assert_not_awaited()

    asyncio.run(run())


def test_failed_stop_does_not_restart():
    async def run():
        entity = alarm()
        await entity.async_turn_on()
        task = entity._task
        entity.hub.values["local"] = False
        assert entity.available
        entity.hub.local.siren.side_effect = TimeoutError()
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_off()
        await asyncio.sleep(0)
        assert task.done() and entity._task is None
        assert entity.is_on is None
        assert events(entity) == ["alert", None]
        assert entity.hub.last_sound["result"] == "local_unconfirmed"
        entity.hub.session.request.assert_not_awaited()

    asyncio.run(run())


def test_shutdown_while_first_request_pending():
    async def run():
        entity = alarm()
        started = asyncio.Event()
        finish = asyncio.Event()

        async def hold(*args):
            started.set()
            await finish.wait()

        entity.hub.local.siren.side_effect = hold
        first = asyncio.create_task(entity.async_turn_on())
        await started.wait()
        closing = asyncio.create_task(entity._shutdown())
        await asyncio.sleep(0)
        finish.set()
        await asyncio.gather(first, closing)
        assert events(entity) == ["alert", None]
        assert not entity.is_on and entity._task is None
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_on()

    asyncio.run(run())


@pytest.mark.parametrize("value", [0, 0.5, 1.5, 301])
def test_number_requires_bounded_whole_seconds(value):
    preferences = AsyncMock()
    setting = HubSirenDuration(connected(), preferences)
    with pytest.raises(HomeAssistantError):
        asyncio.run(setting.async_set_native_value(value))
    preferences.update.assert_not_awaited()


def test_unconfirmed_start_does_not_cancel_next_notification_on_unload():
    async def run():
        entity = alarm()
        hub = entity.hub
        hub.local.siren.side_effect = TimeoutError()
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_on()
        assert entity.is_on is None and not entity._task
        hub.local.play = AsyncMock()
        await hub.signal("double")
        assert entity.is_on is False
        await entity._shutdown()
        assert events(entity) == ["alert"]
        assert hub.last_sound["sound"] == "local-double"

    asyncio.run(run())


def test_stop_during_renewal_is_last_packet():
    async def run():
        entity = alarm()
        started = asyncio.Event()
        finish = asyncio.Event()

        async def hold(*args):
            if args[2]:
                started.set()
                await finish.wait()

        await entity.async_turn_on()
        entity.hub.local.siren.side_effect = hold
        await asyncio.wait_for(started.wait(), 2)
        stopping = asyncio.create_task(entity.async_turn_off())
        await asyncio.sleep(0)
        finish.set()
        await stopping
        await asyncio.sleep(0)
        assert events(entity) == ["alert", "alert", None]
        assert entity._task is None and not entity.is_on

    asyncio.run(run())
