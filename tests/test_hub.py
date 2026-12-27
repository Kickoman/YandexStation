import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import WSMsgType
import pytest

from custom_components.yandex_station.binary_sensor import HubConnection
from custom_components.yandex_station.core.hub import (
    COORDINATOR, METRICS, STALE_AFTER, HubDiscovery, HubGlagol, SaturnHub,
)
from custom_components.yandex_station.core.quasar_info import has_quasar, is_hub
from custom_components.yandex_station.core.yandex_quasar import YandexQuasar
from custom_components.yandex_station.hass.hub import setup_hubs
from custom_components.yandex_station.hass.hass_utils import incluce_devices
from custom_components.yandex_station.sensor import HubSensor


def device(shared=False):
    return {
        "id": "iot-id",
        "name": "Hub",
        "state": "online",
        "type": "devices.types.hub.yandex.saturn",
        "room_name": "Bedroom",
        "quasar_info": {"platform": "saturn", "device_id": "hub-id"},
        "sharing_info": {"shared": True} if shared else None,
        "properties": [],
        "capabilities": [
            {
                "type": COORDINATOR,
                "state": {"value": {
                    "channel": 11,
                    "interference": {
                        "level": "low", "quality_percentage": 95, "lqi": 246,
                        "cca_rssi": -96,
                    },
                }},
            },
        ],
    }


def address(port=1961):
    return {"device_id": "hub-id", "host": "192.0.2.1", "port": port}


@pytest.mark.parametrize("include", [["iot-id"], [{"room_name": "Bedroom"}], []])
def test_import_and_unload(monkeypatch, include):
    quasar = YandexQuasar(None)
    quasar.devices = [device()]
    assert is_hub(device()) and not has_quasar(device())
    assert not quasar.speakers and not quasar.modules
    entry = SimpleNamespace(
        unique_id="demo", options={"include": include}, async_on_unload=Mock()
    )
    hass = SimpleNamespace(
        data={"yandex_station": {"config": {}, "demo": quasar}}, async_create_task=Mock()
    )
    monkeypatch.setattr(
        "custom_components.yandex_station.hass.hub.async_track_time_interval",
        Mock(return_value=Mock()),
    )
    included = incluce_devices(hass, entry)
    setup_hubs(hass, entry, included + included)
    if not include:
        assert not quasar.hubs
        return
    hub = quasar.hubs["hub-id"]
    assert len(quasar.dispatcher["iot-id"]) == 1
    entities = [HubSensor(hub, key) for key in METRICS]
    entities.extend(HubConnection(hub, key) for key in ("local", "cloud"))
    assert len({entity.unique_id for entity in entities}) == 7
    assert all(
        entity.device_info.identifiers == {("yandex_station", "hub-id")}
        for entity in entities
    )
    assert entities[-1].is_on and entities[-2].is_on is None
    hass.async_create_task.assert_not_called()
    for call in entry.async_on_unload.call_args_list:
        call.args[0]()
    assert not quasar.dispatcher["iot-id"]


@pytest.mark.parametrize("reported,expected", [
    ("low", "low"), ("moderate", "medium"), ("medium", "medium"),
    ("high", "high"), ("unrecognized", None), (None, None),
])
def test_interference_always_provides_a_valid_enum(reported, expected):
    hub = SaturnHub(YandexQuasar(None), device())
    sensor = HubSensor(hub, "level")
    hub.values["level"] = reported
    assert sensor.native_value == expected
    assert sensor.native_value is None or sensor.native_value in sensor.options


def test_partial_updates_offline_and_expiry():
    quasar = YandexQuasar(None)
    hub = SaturnHub(quasar, device())
    hub.values["local"] = True
    sensor = HubSensor(hub, "cca_rssi")
    assert sensor.available and sensor.native_value == -96
    quasar.dispatch_update("iot-id", {"capabilities": [
        {"type": COORDINATOR, "state": {"value": {"interference": {"lqi": 0}}}}
    ]})
    assert hub.values["lqi"] == 0 and hub.values["channel"] == 11
    assert sensor.native_value == -96
    quasar.dispatch_update("iot-id", {"state": "offline"})
    assert not sensor.available and hub.values["cloud"] is False
    for key in hub.updated:
        hub.updated[key] -= STALE_AFTER + 1
    hub.tick(None)
    assert hub.values == {"local": True}
    quasar.dispatch_update("iot-id", device())
    assert sensor.available and hub.values["cloud"] is True


@pytest.mark.parametrize("discovered_first", [False, True])
def test_discovery_reconnect_and_cleanup(discovered_first):
    async def run():
        discovery = HubDiscovery()
        if discovered_first:
            discovery.found(address())
        hub = SaturnHub(YandexQuasar(None), device())
        hub.local.version = AsyncMock(side_effect=["1.2", TimeoutError(), "1.3"])
        hub.start(discovery, asyncio.create_task)
        discovery.found(address())
        await hub.task
        assert hub.values["local"] and hub.version == "1.2"
        hub.tick(None)
        hub.tick(None)
        await hub.task
        assert not hub.values["local"] and hub.values["cloud"]
        discovery.found(address(1962))
        await hub.task
        hub.local.version.assert_awaited_with("192.0.2.1", 1962)
        assert hub.version == "1.3"
        hub.tick(None)
        hub.stop()
        discovery.found(address(1963))
        await asyncio.sleep(0)
        assert hub.task.cancelled()
        assert hub.local.version.await_count == 3

    asyncio.run(run())


def test_no_glagol_for_shared_hub():
    discovery = HubDiscovery()
    hub = SaturnHub(YandexQuasar(None), device(shared=True))
    hub.start(discovery, Mock())
    discovery.found(address())
    hub.tick(None)
    assert not hub.task and hub.values.get("local") is None


@pytest.mark.parametrize("status", ["SUCCESS", "ERROR"])
def test_glagol_matches_response_and_only_requests_version(status):
    async def run():
        sent = []

        async def messages():
            for rid in ("other", sent[0]["id"]):
                yield SimpleNamespace(
                    type=WSMsgType.TEXT,
                    json=lambda: dict(
                        status=status, softwareVersion=rid, requestId=rid
                    ),
                )

        ws = Mock(send_json=AsyncMock(side_effect=sent.append), close=AsyncMock())
        ws.__aiter__ = lambda self: messages()
        session = Mock(ws_connect=AsyncMock(return_value=ws))
        client = HubGlagol(session, device())
        client.token = "test"
        client.fingerprint = object()
        if status == "SUCCESS":
            assert await client.version("192.0.2.1", 1961) == sent[0]["id"]
        else:
            with pytest.raises(ValueError):
                await client.version("192.0.2.1", 1961)
            assert client.token is None
        session.ws_connect.assert_awaited_once_with(
            "wss://192.0.2.1:1961", ssl=client.fingerprint
        )
        assert [msg["payload"] for msg in sent] == [{"command": "softwareVersion"}]
        ws.close.assert_awaited_once()

    asyncio.run(run())


def test_hub_diagnostics_exclude_raw_pairing_data():
    from custom_components.yandex_station.diagnostics import _device_diagnostics

    quasar = YandexQuasar(None)
    raw = device()
    raw["parameters"] = {"device_pin_info": {"pin": "sensitive"}}
    hub = quasar.hubs["hub-id"] = SaturnHub(quasar, raw)
    hub.local.token = "secret"
    report = _device_diagnostics(raw, quasar)
    assert report["values"]["lqi"] == 246
    assert all(
        value not in str(report)
        for value in ("sensitive", "secret", "hub-id", "iot-id")
    )


def test_account_address_without_mdns_and_late_announcement():
    async def run():
        hub = SaturnHub(YandexQuasar(None), device())
        hub.local.account_endpoint = AsyncMock(return_value=("192.0.2.1", 1961))
        hub.local.version = AsyncMock(return_value="1.0")
        discovery = HubDiscovery()
        hub.start(discovery, asyncio.create_task)
        await hub.task
        assert hub.values["local"] is True
        hub.local.version.assert_awaited_once_with("192.0.2.1", 1961)
        discovery.found(address(1962))
        await hub.task
        hub.local.version.assert_awaited_with("192.0.2.1", 1962)
        hub.stop()

    asyncio.run(run())
