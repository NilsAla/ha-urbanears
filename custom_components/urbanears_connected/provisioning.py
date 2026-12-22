"""Bring a new speaker into the home network through its own setup Wi-Fi."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
import logging
import re

from aiohasupervisor import SupervisorError, SupervisorTimeoutError
from aiohasupervisor.models import (
    InterfaceMethod,
    InterfaceType,
    IPv4Config,
    IPv6Config,
    NetworkInterface,
    NetworkInterfaceConfig,
    WifiConfig,
    WifiMode,
)
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from homeassistant.components import zeroconf
from homeassistant.components.hassio import get_supervisor_client
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.hassio import is_hassio
from homeassistant.util.hass_dict import HassKey

from .api import FsApi, FsApiConnectionError, FsApiError
from .const import DEFAULT_PIN, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Adapters that a setup dialog uses right now.
DATA_BORROWED: HassKey[set[str]] = HassKey(f"{DOMAIN}_borrowed_wifi")

# A speaker in setup mode opens a Wi-Fi like "Baggen_Vinyl_Black_12:ab".
SETUP_SSID = re.compile(r"(baggen|stammen)_.*[0-9a-f]{2}:[0-9a-f]{2}", re.IGNORECASE)

# Give the Wi-Fi of the server back even if the dialog is simply left open.
RELEASE_DELAY = 600
FIND_TIMEOUT = 150
CONTACT_ATTEMPTS = 8
# Joining can take longer than the client of the Supervisor waits for a reply.
JOIN_ATTEMPTS = 25
CONTACT_DELAY = 1.5
SERVICE_TYPES = [
    "_airplay._tcp.local.",
    "_googlecast._tcp.local.",
    "_http._tcp.local.",
]


class ProvisioningError(Exception):
    """The setup cannot continue; the message is a translation key."""


@dataclass(frozen=True, slots=True)
class NewSpeaker:
    """A speaker in setup mode."""

    mac: str
    name: str
    model: str


@dataclass(frozen=True, slots=True)
class HomeNetwork:
    """A Wi-Fi the speaker can see."""

    key: int
    ssid: str
    secured: bool
    signal: int


def encrypt_passphrase(public_key: str, passphrase: str) -> str:
    """Encrypt a Wi-Fi password with the "exponent:modulus" key of the speaker."""
    try:
        exponent, modulus = (int(part, 16) for part in public_key.split(":"))
        key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
        return key.encrypt(passphrase.encode(), padding.PKCS1v15()).hex()
    except ValueError as err:
        raise ProvisioningError("setup_rejected") from err


def _is_setup_ssid(ssid: str | None) -> bool:
    """Return if this is the setup Wi-Fi of a speaker."""
    return bool(ssid and SETUP_SSID.fullmatch(ssid))


class SetupWifi:
    """Use the idle Wi-Fi adapter of the Home Assistant server.

    An adapter that is switched on belongs to the user and is never touched.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self._borrowed = hass.data.setdefault(DATA_BORROWED, set())
        self._interface: str | None = None
        self._cancel_release: CALLBACK_TYPE | None = None

    async def _find_adapter(self) -> NetworkInterface:
        """Return a Wi-Fi adapter that is not in use."""
        if not is_hassio(self._hass):
            raise ProvisioningError("no_wifi")
        info = await get_supervisor_client(self._hass).network.info()
        adapters = [i for i in info.interfaces if i.type is InterfaceType.WIRELESS]
        if not adapters:
            raise ProvisioningError("no_wifi")
        if any(adapter.interface in self._borrowed for adapter in adapters):
            raise ProvisioningError("already_in_progress")
        for adapter in adapters:
            if not adapter.enabled:
                return adapter
        for adapter in adapters:
            # Left over from a setup that a restart interrupted.
            if (
                not adapter.primary
                and adapter.wifi
                and _is_setup_ssid(adapter.wifi.ssid)
            ):
                return adapter
        raise ProvisioningError("wifi_in_use")

    async def scan(self) -> list[str]:
        """Return the setup Wi-Fis in range, strongest first."""
        try:
            adapter = await self._find_adapter()
            network = get_supervisor_client(self._hass).network
            if adapter.enabled:
                await network.update_interface(
                    adapter.interface, NetworkInterfaceConfig(enabled=False)
                )
            found = await network.access_points(adapter.interface)
        except SupervisorError as err:
            _LOGGER.debug("Wi-Fi scan failed: %s", err)
            raise ProvisioningError("scan_failed") from err
        found.sort(key=lambda ap: ap.signal, reverse=True)
        return list(dict.fromkeys(ap.ssid for ap in found if _is_setup_ssid(ap.ssid)))

    async def connect(self, ssid: str) -> str:
        """Join a setup Wi-Fi and return the address of the speaker."""
        client = get_supervisor_client(self._hass)
        try:
            adapter = await self._find_adapter()
            self._interface = adapter.interface
            self._borrowed.add(adapter.interface)
            self._cancel_release = async_call_later(
                self._hass, RELEASE_DELAY, self._release_later
            )
            # An open network is the default of the Supervisor.
            config = NetworkInterfaceConfig(
                enabled=True,
                ipv4=IPv4Config(method=InterfaceMethod.AUTO),
                ipv6=IPv6Config(method=InterfaceMethod.DISABLED),
                wifi=WifiConfig(mode=WifiMode.INFRASTRUCTURE, ssid=ssid),
            )
            try:
                await client.network.update_interface(adapter.interface, config)
            except SupervisorTimeoutError:
                _LOGGER.debug("The Supervisor is still joining %s", ssid)
            for _ in range(JOIN_ATTEMPTS):
                adapter = await client.network.interface_info(adapter.interface)
                if adapter.ipv4 and adapter.ipv4.address:
                    # The speaker has the first address and names no gateway.
                    return str(adapter.ipv4.address[0].network.network_address + 1)
                await asyncio.sleep(CONTACT_DELAY)
        except SupervisorError as err:
            _LOGGER.warning("Cannot join the setup Wi-Fi %s: %s", ssid, err)
            await self.release()
            raise ProvisioningError("cannot_join") from err
        except BaseException:
            self.release_soon()
            raise
        await self.release()
        raise ProvisioningError("cannot_join")

    @property
    def connected(self) -> bool:
        """Return if the adapter is borrowed at the moment."""
        return self._interface is not None

    async def _release_later(self, _now: datetime) -> None:
        """Release after the timeout."""
        self._cancel_release = None
        await self.release()

    @callback
    def release_soon(self) -> None:
        """Release from a place that cannot wait."""
        if self.connected:
            self._hass.async_create_task(self.release(), "Release setup Wi-Fi")

    async def release(self) -> None:
        """Forget the setup Wi-Fi and switch the adapter off again."""
        if self._cancel_release:
            self._cancel_release()
            self._cancel_release = None
        interface, self._interface = self._interface, None
        if interface is None:
            return
        try:
            await get_supervisor_client(self._hass).network.update_interface(
                interface, NetworkInterfaceConfig(enabled=False)
            )
        except SupervisorError as err:
            _LOGGER.warning(
                "Cannot switch off %s; do it in the network settings: %s",
                interface,
                err,
            )
        finally:
            self._borrowed.discard(interface)


class SpeakerSetup:
    """Configure one speaker while connected to its setup Wi-Fi."""

    def __init__(self, hass: HomeAssistant, host: str) -> None:
        """Initialize."""
        self._api = FsApi(async_get_clientsession(hass), host, DEFAULT_PIN)

    async def identify(self) -> NewSpeaker:
        """Read which speaker this is; it may need a moment to answer."""
        for attempt in range(CONTACT_ATTEMPTS):
            if attempt:
                await asyncio.sleep(CONTACT_DELAY)
            try:
                values = await self._api.get_many(
                    ("sys.info.radioId", "sys.info.friendlyName", "sys.info.modelName")
                )
            except FsApiConnectionError:
                continue
            except FsApiError as err:
                raise ProvisioningError("not_supported") from err
            if not (mac := values["sys.info.radioId"]):
                break
            model = str(values["sys.info.modelName"] or "Baggen")
            return NewSpeaker(
                mac=format_mac(str(mac)),
                name=str(values["sys.info.friendlyName"] or model),
                model=model,
            )
        raise ProvisioningError("not_supported")

    async def networks(self) -> list[HomeNetwork]:
        """Return the networks the speaker sees, strongest first."""
        try:
            items = await self._api.get_list("sys.net.wlan.scanList")
            if not items:
                await self._api.set("sys.net.wlan.scan", 1)
                for _ in range(CONTACT_ATTEMPTS):
                    await asyncio.sleep(CONTACT_DELAY)
                    if items := await self._api.get_list("sys.net.wlan.scanList"):
                        break
        except FsApiError as err:
            raise ProvisioningError("setup_rejected") from err
        best: dict[str, HomeNetwork] = {}
        for item in items:
            try:
                raw = bytes.fromhex(str(item.get("ssid") or ""))
            except ValueError:
                continue
            ssid = raw.rstrip(b"\0").decode("utf-8", "replace")
            if not ssid or _is_setup_ssid(ssid):
                continue
            network = HomeNetwork(
                key=item["key"],
                ssid=ssid,
                secured=item.get("privacy") != 0,
                signal=int(item.get("rssi") or 0),
            )
            if ssid not in best or network.signal > best[ssid].signal:
                best[ssid] = network
        return sorted(best.values(), key=lambda n: n.signal, reverse=True)

    async def apply(self, ssid: str, passphrase: str, name: str) -> None:
        """Send the network settings; the speaker then leaves setup mode."""
        # Entry numbers can change between two scans, so look the network up now.
        network = next((n for n in await self.networks() if n.ssid == ssid), None)
        if network is None:
            raise ProvisioningError("network_gone")
        try:
            await self._api.set("sys.info.friendlyName", name)
            await self._api.set("sys.net.wlan.selectAP", network.key)
            if network.secured:
                key = await self._api.get("sys.rsa.publicKey")
                await self._api.set(
                    "sys.net.wlan.setPassphrase",
                    encrypt_passphrase(str(key), passphrase),
                )
        except FsApiError as err:
            _LOGGER.warning("The speaker rejected the network settings: %s", err)
            raise ProvisioningError("setup_rejected") from err
        try:
            await self._api.set("sys.net.commitChanges", 1)
        except FsApiConnectionError:
            # It changes the network at once, so the reply often gets lost.
            pass
        except FsApiError as err:
            _LOGGER.warning("The speaker did not apply the settings: %s", err)
            raise ProvisioningError("setup_rejected") from err


async def async_find_speaker(
    hass: HomeAssistant, speaker: NewSpeaker, name: str, timeout: float = FIND_TIMEOUT
) -> str:
    """Wait until the speaker appears in the home network, return its address."""
    aiozc = await zeroconf.async_get_async_instance(hass)
    candidates: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    words = (speaker.model.casefold(), name.casefold())

    @callback
    def changed(
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
        state_change: ServiceStateChange,
    ) -> None:
        if state_change is not ServiceStateChange.Removed and any(
            word in name.casefold() for word in words
        ):
            candidates.put_nowait((service_type, name))

    async def search() -> str:
        while True:
            service_type, service = await candidates.get()
            info = AsyncServiceInfo(service_type, service)
            if not await info.async_request(aiozc.zeroconf, 3000):
                continue
            for host in info.parsed_addresses(IPVersion.V4Only):
                api = FsApi(async_get_clientsession(hass), host, DEFAULT_PIN)
                try:
                    mac = await api.get("sys.info.radioId")
                except (FsApiError, ValueError):
                    # Still starting: look again in a moment.
                    asyncio.get_running_loop().call_later(
                        5, candidates.put_nowait, (service_type, service)
                    )
                    continue
                if format_mac(str(mac)) == speaker.mac:
                    return host

    browser = AsyncServiceBrowser(aiozc.zeroconf, SERVICE_TYPES, handlers=[changed])
    try:
        async with asyncio.timeout(timeout):
            return await search()
    except TimeoutError as err:
        raise ProvisioningError("not_found") from err
    finally:
        await browser.async_cancel()
