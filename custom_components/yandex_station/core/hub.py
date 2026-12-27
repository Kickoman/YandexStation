"""Saturn sound actions and independent cloud and LAN diagnostics."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import ssl
import time
import uuid

import aiohttp

from .hub_buzzer import LOCAL_SOUNDS, Note, buzzer_command, sequence_command, siren_command
from .yandex_glagol import YandexGlagol
from .yandex_quasar import Dispatcher

_LOGGER = logging.getLogger(__name__)
BUZZER = "devices.capabilities.buzzer"
PLAY_SOUND = "buzzer_sound_play"
# Only advertise sound IDs observed in Saturn scenario actions.
HUB_SOUNDS = {
    "notification-1": "Уведомление 1",
    "notification-2": "Уведомление 2",
    "notification-3": "Уведомление 3",
    "notification-5": "Уведомление 5",
    "ring-2": "Звонок 2",
    "ring-5": "Звонок 5",
    "alarm-1": "Сирена 1",
    "alarm-2": "Сирена 2",
    "alarm-3": "Сирена 3",
    "alarm-5": "Сирена 5",
}
# Unprefixed preset names follow the hub's policy. Existing wire IDs always
# request their original transport. Never substitute a cloud siren for a chime.
TRANSPORTS = ("auto", "local", "cloud")
PRESETS = {key[6:].replace("-", "_"): key for key in LOCAL_SOUNDS}
CLOUD_EQUIVALENTS = {
    "beep": "notification-1",
    "double": "notification-2",
    "triple": "notification-3",
    "low": "notification-5",
    "doorbell": "ring-2",
}
COORDINATOR = "devices.capabilities.zigbee_coordinator"
METRICS = ("channel", "level", "quality_percentage", "lqi", "cca_rssi")
# The integration refreshes the cloud snapshot every five minutes.
STALE_AFTER = 11 * 60


class HubSoundError(Exception):
    """The sound was rejected or its execution could not be confirmed."""


class HubDiscovery(Dispatcher):
    """Keep announcements made before the corresponding account finishes setup."""

    def __init__(self):
        super().__init__()
        self.addresses = {}

    def found(self, info):
        key = info["device_id"]
        endpoint = (info["host"], info["port"])
        if self.addresses.get(key) != endpoint:
            self.addresses[key] = endpoint
            self.dispatch_update(key, endpoint)


class HubGlagol:
    """Pin the device certificate and correlate each reply on its own socket."""

    def __init__(self, session, device):
        self.session = session
        self.device = device
        self.token = None
        self.fingerprint = None

    async def account_endpoint(self):
        response = await self.session.get("https://quasar.yandex.net/glagol/device_list")
        data = json.loads(await response.text())
        did = self.device["quasar_info"]["device_id"]
        for item in data["devices"]:
            if item["id"] == did and item["platform"] == "saturn":
                pem = item["glagol"]["security"]["server_certificate"]
                der = ssl.PEM_cert_to_DER_cert(pem)
                self.fingerprint = aiohttp.Fingerprint(hashlib.sha256(der).digest())
                network = item.get("networkInfo") or {}
                port = network.get("external_port")
                if not isinstance(port, int) or not 1 <= port <= 65535:
                    return None
                for host in network.get("ip_addresses") or ():
                    try:
                        ip = ipaddress.IPv4Address(host)
                    except ValueError:
                        continue
                    if ip.is_private and not (ip.is_loopback or ip.is_unspecified):
                        return str(ip), port
                return None
        raise ValueError("Hub absent from account Glagol list")

    async def version(self, host, port):
        if self.fingerprint is None:
            await self.account_endpoint()
        if not self.token:
            self.token = await YandexGlagol(self.session, self.device).get_device_token()

        data = await self._request(host, port, {"command": "softwareVersion"})
        version = data.get("softwareVersion")
        if isinstance(version, str) and version:
            return version
        self.token = None
        raise ValueError("Missing softwareVersion")

    async def play(self, host, port, sound):
        # Sounds may only use credentials cached by the health check.
        if not self.token or self.fingerprint is None:
            raise HubSoundError("Нет авторизованного подключения Glagol.")
        payload = buzzer_command(sound) if isinstance(sound, str) else sequence_command(sound)
        await self._request(host, port, payload)

    async def siren(self, host, port, tone):
        if not self.token or self.fingerprint is None:
            raise HubSoundError("Нет авторизованного подключения Glagol.")
        await self._request(host, port, siren_command(tone))

    async def _request(self, host, port, payload):
        request_id = str(uuid.uuid4())
        # Pin the certificate from the account before sending the token to an
        # address learned via mDNS. The hub uses a self-signed certificate.
        address = ipaddress.ip_address(host)
        if address.version == 6:
            host = f"[{address}]"
        try:
            ws = await self.session.ws_connect(
                f"wss://{host}:{port}", ssl=self.fingerprint
            )
        except aiohttp.ServerFingerprintMismatch:
            self.fingerprint = self.token = None
            raise

        try:
            await ws.send_json(
                {
                    "conversationToken": self.token,
                    "id": request_id,
                    "payload": payload,
                    "sentTime": int(time.time() * 1000),
                }
            )
            async for message in ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                data = message.json()
                if data.get("requestId") != request_id:
                    continue
                if data.get("status") == "SUCCESS":
                    return data
                break
            self.token = None
            raise ValueError("No matching Glagol acknowledgement")
        finally:
            await ws.close()


class SaturnHub(Dispatcher):
    """One subscription and one local client shared by all hub entities."""

    def __init__(self, quasar, device):
        super().__init__()
        self.device = device
        self.did = device["quasar_info"]["device_id"]
        self.shared = bool(device.get("sharing_info"))
        self.session = quasar.session
        self.has_buzzer = any(
            cap.get("type") == BUZZER
            and (cap.get("parameters") or {}).get("instance") == PLAY_SOUND
            for cap in device.get("capabilities") or ()
        )
        self.sending = False
        self.sound_lock = asyncio.Lock()
        self.siren_active = False
        self.siren_tone = "alert"
        self.siren_duration = 10
        self.transport = "auto"
        self.preset = "beep"
        self.library = {}
        self.last_sound = {}
        self.local_enabled = not self.shared
        self.local = HubGlagol(quasar.session, device)
        self.endpoint = None
        self.values = {}
        self.updated = {}
        self.version = None
        self.task = None
        self.unsub = [quasar.subscribe_update(device["id"], self.cloud_update)]
        self.cloud_update(device)

    @property
    def local_ready(self):
        return bool(
            self.has_buzzer and not self.shared and self.endpoint
            and self.values.get("local") and self.local.token
            and self.local.fingerprint is not None
        )

    @property
    def preset_options(self):
        if self.transport == "cloud" or not self.local_enabled:
            return tuple(CLOUD_EQUIVALENTS)
        return (*PRESETS, *self.library)

    @property
    def button_sound(self):
        # Keep the saved LAN preference when switching to cloud and back.
        if self.preset not in PRESETS and self.preset not in self.preset_options:
            return None
        return self.preset if self.preset in self.preset_options else "beep"

    def resolve_sound(self, sound=None, transport=None):
        """Choose before sending. Never switch routes on an ambiguous result."""
        mode = self.transport if transport is None else transport
        if mode not in TRANSPORTS:
            raise HubSoundError("Неизвестный способ управления.")
        sound = self.button_sound if sound is None else sound
        if sound is None:
            raise HubSoundError("Сохранённый сигнал недоступен. Проверьте библиотеку и режим хаба.")
        if sound in self.library:
            if mode == "cloud" or self.transport == "cloud":
                raise HubSoundError("Пользовательские сигналы доступны только локально.")
            return "local", sound
        if sound in LOCAL_SOUNDS:
            if mode == "cloud":
                raise HubSoundError("Этот звук доступен только локально.")
            return "local", sound
        if sound in HUB_SOUNDS:
            if mode == "local":
                raise HubSoundError("Этот звук доступен только через Яндекс.")
            return "cloud", sound
        if sound not in PRESETS:
            raise HubSoundError("Неизвестный сигнал хаба.")
        if mode == "auto":
            if self.local_ready:
                mode = "local"
            elif not self.local_enabled or self.values.get("local") is False:
                mode = "cloud"
            else:
                raise HubSoundError("Локальная связь ещё не проверена.")
        if mode == "local":
            return "local", PRESETS[sound]
        if sound not in CLOUD_EQUIVALENTS:
            raise HubSoundError("Для этого сигнала нет облачного аналога.")
        return "cloud", CLOUD_EQUIVALENTS[sound]

    async def signal(self, sound=None, transport=None, *, notes=None):
        """Handle both the button and action. Report acknowledgement, not playback."""
        if self.siren_active:
            raise HubSoundError("Сначала остановите сирену.")
        if self.sound_lock.locked() or self.sending:
            raise HubSoundError("Хаб уже обрабатывает запрос звука.")
        async with self.sound_lock:
            await self._signal(sound, transport, notes)

    async def _signal(self, sound, transport, notes):
        status = "not_sent"
        route = None
        selected = self.button_sound if sound is None else sound
        try:
            if notes is not None:
                if self.transport == "cloud" or transport == "cloud":
                    raise HubSoundError("Пользовательские сигналы доступны только локально.")
                route = "local"
            else:
                route, selected = self.resolve_sound(sound, transport)
                if selected in self.library:
                    notes = self.library[selected].notes
            if route == "local" and not self.local_ready:
                raise HubSoundError("Локальная связь с хабом недоступна.")
            if route == "cloud" and self.values.get("cloud") is False:
                raise HubSoundError("По данным Яндекса хаб недоступен.")
            status = route + "_unconfirmed"
            if route == "local":
                await self.play_local(notes if notes is not None else selected)
            else:
                await self.play_sound(selected)
            status = route + "_accepted"
        finally:
            self.last_sound = {
                "result": status,
                "transport": route,
                "sound": selected,
            }
            self.dispatch_update("state", self.values)

    async def play_local(self, sound: str | tuple[Note, ...]):
        """One LAN request only. An acknowledgement cannot confirm audible output."""
        if (isinstance(sound, str) and sound not in LOCAL_SOUNDS) or not self.local_ready:
            raise HubSoundError("Локальная связь с хабом недоступна.")
        if self.siren_active or self.sending:
            raise HubSoundError("Хаб уже обрабатывает запрос звука.")
        self.sending = True
        endpoint = self.endpoint
        try:
            await asyncio.wait_for(self.local.play(*endpoint, sound), 8)
        except Exception as exc:
            _LOGGER.debug("Saturn LAN sound failed (%s)", type(exc).__name__)
            if endpoint == self.endpoint and not self.local.token:
                self.values["local"] = False
                self.dispatch_update("state", self.values)
            raise HubSoundError(
                "Хаб не подтвердил команду. Повтор и отправка через облако исключены."
            ) from None
        finally:
            self.sending = False

    async def play_sound(self, sound: str):
        """Submit a single action. A lost acknowledgement must not trigger a replay."""
        if not self.has_buzzer or sound not in HUB_SOUNDS:
            raise HubSoundError("Этот звук или хаб не поддерживается.")
        if self.values.get("cloud") is False:
            raise HubSoundError("По данным Яндекса хаб недоступен.")
        if self.siren_active or self.sending:
            raise HubSoundError("Хаб уже обрабатывает запрос звука.")
        action = {
            "type": BUZZER,
            "state": {
                "instance": PLAY_SOUND,
                "value": {"sound": sound, "sound_name": HUB_SOUNDS[sound]},
            },
        }
        device_id = self.device["id"]
        self.sending = True
        try:
            response = await self.session.request(
                "post",
                f"https://iot.quasar.yandex.ru/m/user/devices/{device_id}/actions",
                json={"actions": [action]},
                retry=0,
                allow_redirects=False,
                timeout=8,
            )
            data = await response.json()
            if data.get("status") != "ok":
                raise HubSoundError("Яндекс отклонил запрос звука.")
            for device in data.get("devices", []):
                if device.get("id") != device_id:
                    continue
                for cap in device.get("capabilities", []):
                    if cap.get("type") != BUZZER:
                        continue
                    state = cap.get("state") or {}
                    if state.get("instance") not in (None, PLAY_SOUND):
                        continue
                    result = state.get("action_result") or {}
                    if result.get("status") == "DONE":
                        return
                    if result.get("status") == "ERROR":
                        raise HubSoundError("Яндекс сообщил об ошибке воспроизведения.")
        except HubSoundError:
            raise
        except Exception as exc:
            _LOGGER.debug("Saturn sound request failed (%s)", type(exc).__name__)
        finally:
            self.sending = False
        raise HubSoundError("Яндекс не подтвердил результат. Запрос не повторялся.")

    def start(self, discovery, create_task):
        self.create_task = create_task
        self.local_enabled = discovery is not None and not self.shared
        if not self.local_enabled:
            return
        self.unsub.append(discovery.subscribe_update(self.did, self.set_address))
        if self.did in discovery.addresses:
            self.set_address(discovery.addresses[self.did])
        else:
            self.task = self.create_task(self._resolve())

    async def _resolve(self):
        # Multicast may be filtered. Use only a private address reported for
        # this exact account device and verify its certificate on connect.
        try:
            endpoint = await asyncio.wait_for(self.local.account_endpoint(), 12)
        except Exception as exc:
            _LOGGER.debug("Saturn address unavailable (%s)", type(exc).__name__)
            return
        if endpoint and not self.endpoint:
            self.endpoint = endpoint
            await self._probe(endpoint)

    def set_address(self, endpoint):
        if self.endpoint == endpoint:
            return
        if self.task:
            self.task.cancel()
        self.endpoint = endpoint
        self.values.pop("local", None)
        self.dispatch_update("state", self.values)
        self.task = self.create_task(self._probe(endpoint))

    def stop(self):
        for unsubscribe in self.unsub:
            unsubscribe()
        self.unsub.clear()
        if self.task:
            self.task.cancel()
        self.local.token = None
        self.endpoint = None

    def cloud_update(self, device):
        now = time.monotonic()
        if "state" in device:
            self.values["cloud"] = {"online": True, "offline": False}.get(
                device["state"]
            )
            self.updated["cloud"] = now
        for item in device.get("capabilities") or ():
            if item.get("type") != COORDINATOR:
                continue
            value = (item.get("state") or {}).get("value")
            if not isinstance(value, dict):
                for key in METRICS:
                    self.values.pop(key, None)
                    self.updated.pop(key, None)
                continue
            for key in METRICS:
                source = value if key == "channel" else value.get("interference") or {}
                if key in source:
                    self.values[key] = source[key]
                    self.updated[key] = now
        self.dispatch_update("state", self.values)

    def tick(self, _now):
        now = time.monotonic()
        expired = [key for key, ts in self.updated.items() if now - ts > STALE_AFTER]
        for key in expired:
            self.updated.pop(key)
            self.values.pop(key, None)
        if expired:
            self.dispatch_update("state", self.values)
        if self.task and self.task.done():
            if self.endpoint:
                self.task = self.create_task(self._probe(self.endpoint))
            else:
                self.task = self.create_task(self._resolve())

    async def _probe(self, endpoint):
        try:
            self.version = await asyncio.wait_for(self.local.version(*endpoint), 15)
            connected = True
        except Exception as exc:
            # Do not log request data, credentials or LAN addresses.
            _LOGGER.debug("Saturn local check failed (%s)", type(exc).__name__)
            connected = False
        if endpoint == self.endpoint:
            self.values["local"] = connected
            if not connected and self.local.fingerprint is None:
                self.endpoint = None
            self.dispatch_update("state", self.values)
