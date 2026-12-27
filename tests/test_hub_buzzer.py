"""Authenticated Saturn LAN chimes. No network or audio required."""

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import WSMsgType
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.yandex_station.button import HubLocalButton, HubSoundButton
from custom_components.yandex_station.core.hub_buzzer import LOCAL_SOUNDS, buzzer_command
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
