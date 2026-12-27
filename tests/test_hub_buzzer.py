"""Authenticated Saturn LAN chimes. No network or audio required."""

import asyncio
import base64
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import WSMsgType
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.yandex_station.button import HubLocalButton, HubSoundButton
from custom_components.yandex_station.core.hub_buzzer import (
    LOCAL_SOUNDS, MAX_MESSAGE_BYTES, Note, buzzer_command, encode_midi, sequence_command,
)
from .test_hub_sound import make_hub


def connected():
    hub = make_hub()
    hub.endpoint = ("192.0.2.1", 1961)
    hub.values.update(local=True, cloud=False)
    hub.local.token = "test"
    hub.local.fingerprint = object()
    hub.local.account_endpoint = AsyncMock(side_effect=AssertionError)
    return hub


def test_exact_two_note_message():
    # Match the 390 ms sequence verified on Saturn firmware 0.380.1.18.
    name = b"buzzer_play_directive"
    midi = bytes.fromhex(
        "4d546864 00000006 0000 0001 0064 4d54726b 0000001b "
        "00ff510307a120 00904c40 18804c00 1e905140 18805100 00ff2f00"
    )
    raw = b"\x0a\x33\x0a\x31" + midi + b"\xc2\x3e\x15" + name
    data = b"\x0a\x15" + name + b"\x50\x01\x62\x4d" + raw
    assert buzzer_command("local-double") == {
        "command": "externalCommandBypass",
        "data": base64.b64encode(data).decode(),
    }


@pytest.mark.parametrize("sound", LOCAL_SOUNDS)
def test_send_once_without_cloud(sound):
    async def run():
        hub = connected()
        sent = []

        async def messages():
            for rid in ("other", sent[0]["id"]):
                yield SimpleNamespace(
                    type=WSMsgType.TEXT,
                    json=lambda: {"requestId": rid, "status": "SUCCESS" if rid != "other" else "ERROR"},
                )

        ws = Mock(send_json=AsyncMock(side_effect=sent.append), close=AsyncMock())
        ws.__aiter__ = lambda self: messages()
        hub.session.ws_connect = AsyncMock(return_value=ws)
        await HubSoundButton(hub).async_play_hub_sound(sound)
        hub.session.ws_connect.assert_awaited_once_with(
            "wss://192.0.2.1:1961", ssl=hub.local.fingerprint
        )
        assert [m["payload"] for m in sent] == [buzzer_command(sound)]
        ws.close.assert_awaited_once()
        hub.local.account_endpoint.assert_not_awaited()
        hub.session.request.assert_not_awaited()
        assert not hub.sending

    asyncio.run(run())


def test_local_button_uses_double():
    hub = connected()
    hub.local.play = AsyncMock()
    button = HubLocalButton(hub)
    assert button.available
    asyncio.run(button.async_press())
    hub.local.play.assert_awaited_once_with(*hub.endpoint, "local-double")
    hub.session.request.assert_not_awaited()


@pytest.mark.parametrize("reason", ["token", "cert", "endpoint", "shared", "offline", "busy", "timeout"])
def test_no_fallback_or_replay(reason):
    hub = connected()
    hub.values["cloud"] = True
    if reason == "token":
        hub.local.token = None
    if reason == "cert":
        hub.local.fingerprint = None
    if reason == "endpoint":
        hub.endpoint = None
    if reason == "shared":
        hub.shared = True
    if reason == "offline":
        hub.values["local"] = False
    hub.sending = reason == "busy"
    hub.local.play = AsyncMock(side_effect=TimeoutError("secret"))
    button = HubLocalButton(hub)
    assert button.available == (reason in ("busy", "timeout"))
    with pytest.raises(HomeAssistantError) as err:
        asyncio.run(button.async_press())
    assert "secret" not in str(err.value)
    assert hub.local.play.await_count == int(reason == "timeout")
    assert hub.sending == (reason == "busy")
    hub.session.request.assert_not_awaited()


def test_presets_are_distinct_and_finite():
    tracks = {encode_midi(notes) for notes in LOCAL_SOUNDS.values()}
    assert len(tracks) == len(LOCAL_SOUNDS)
    for sound, notes in LOCAL_SOUNDS.items():
        data = base64.b64decode(buzzer_command(sound)["data"], validate=True)
        assert len(data) <= MAX_MESSAGE_BYTES
        assert encode_midi(notes) in data
        assert sum(n.gap_ms + n.duration_ms for n in notes) <= 3600


@pytest.mark.parametrize("sound,expected", [
    ("local-beep", "00904c40 28804c00"),
    ("local-alert", "00905440 30805400 04904c40 30804c00 " * 3),
])
def test_original_tracks_unchanged(sound, expected):
    assert encode_midi(LOCAL_SOUNDS[sound])[29:-4] == bytes.fromhex(expected)


@pytest.mark.parametrize("ms,vlq", [
    (5, "01"), (635, "7f"), (640, "8100"), (800, "8120"),
    (2000, "8310"), (5000, "8768"),
])
def test_duration_encoding(ms, vlq):
    raw = encode_midi([Note(57, ms)])
    assert raw[29:-4] == bytes.fromhex(f"00 90 39 40 {vlq} 80 39 00")
    assert struct.unpack(">4sIHHH4sI", raw[:22]) == (
        b"MThd", 6, 0, 1, 100, b"MTrk", len(raw) - 22,
    )
    assert raw[22:29] == bytes.fromhex("00 ff 51 03 07 a1 20")
    assert raw[-4:] == bytes.fromhex("00 ff 2f 00")


def test_long_gap_and_duration_in_one_note():
    raw = encode_midi(iter([Note(105, 2000, 3000)]))
    assert raw[29:-4] == bytes.fromhex("84 58 90 69 40 83 10 80 69 00")


def test_multibyte_protobuf_lengths():
    notes = [Note(69, 150)] * 12
    raw = base64.b64decode(sequence_command(notes)["data"])
    # The 129-byte MIDI file is nested in two messages with little-endian varints.
    assert raw[25:34] == bytes.fromhex("62 9f 01 0a 84 01 0a 81 01")
    assert raw[34:163] == encode_midi(notes)


@pytest.mark.parametrize("notes", [
    [], [Note(56, 100)], [Note(106, 100)], [Note(60, 0)], [Note(60, -5)],
    [Note(60, 51)], [Note(60, 50, 1)], [Note(60, 50, -5)],
    [Note(60, 50, False)], [Note(60.0, 100)], [Note(60, "100")], [(60, 100, 0)],
    [Note(60, 5005)], [Note(60, 2500), Note(60, 2500, 5)],
    [Note(60, 100)] * 25,  # Fits the time limit but exceeds the envelope budget.
])
def test_invalid_sequences_are_rejected(notes):
    with pytest.raises(ValueError):
        sequence_command(notes)
