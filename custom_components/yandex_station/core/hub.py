"""Read-only Saturn diagnostics. Cloud status and local reachability are independent."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import ssl
import time
import uuid

import aiohttp

from .yandex_glagol import YandexGlagol
from .yandex_quasar import Dispatcher

_LOGGER = logging.getLogger(__name__)
COORDINATOR = "devices.capabilities.zigbee_coordinator"
METRICS = ("channel", "level", "quality_percentage", "lqi", "cca_rssi")
# The integration refreshes the cloud snapshot every five minutes.
STALE_AFTER = 11 * 60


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
    """One bounded, correlated softwareVersion request per health check."""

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
                    "payload": {"command": "softwareVersion"},
                    "sentTime": int(time.time() * 1000),
                }
            )
            async for message in ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    break
                data = message.json()
                if data.get("requestId") != request_id:
                    continue
                version = data.get("softwareVersion")
                if (
                    data.get("status") == "SUCCESS"
                    and isinstance(version, str)
                    and version
                ):
                    return version
                break
            self.token = None
            raise ValueError("No matching softwareVersion response")
        finally:
            await ws.close()


class SaturnHub(Dispatcher):
    """One subscription and one local client shared by all hub entities."""

    def __init__(self, quasar, device):
        super().__init__()
        self.device = device
        self.did = device["quasar_info"]["device_id"]
        self.shared = bool(device.get("sharing_info"))
        self.local = HubGlagol(quasar.session, device)
        self.endpoint = None
        self.values = {}
        self.updated = {}
        self.version = None
        self.task = None
        self.unsub = [quasar.subscribe_update(device["id"], self.cloud_update)]
        self.cloud_update(device)

    def start(self, discovery, create_task):
        self.create_task = create_task
        if discovery is None or self.shared:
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
