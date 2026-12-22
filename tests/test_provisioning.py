"""Setup of a new speaker with a simulated Supervisor and speaker."""

from ipaddress import IPv4Interface
from types import SimpleNamespace as NS
from unittest.mock import patch

from aiohasupervisor import SupervisorError, SupervisorTimeoutError
from aiohasupervisor.models import InterfaceType
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.urbanears_connected import provisioning
from custom_components.urbanears_connected.api import FsApiConnectionError
from custom_components.urbanears_connected.provisioning import ProvisioningError
from custom_components.urbanears_connected.setup_discovery import (
    SCAN_INTERVAL,
    async_setup_discovery,
)

from .conftest import DOMAIN, MAC, FakeSpeaker

SSID = "Baggen_Vinyl_Black_12:ab"
NEW_MAC = "30:58:90:00:12:ab"
SETUP_HOST = "172.24.0.1"
COMPONENT = f"custom_components.{DOMAIN}"


class FakeNetwork:
    """The network part of the Supervisor."""

    def __init__(self):
        self.visible = ["Heimnetz", SSID]
        self.updates = []
        self.fail_join = False
        self.slow_join = 0
        self.adapter = NS(
            interface="wlan0",
            type=InterfaceType.WIRELESS,
            enabled=False,
            primary=False,
            wifi=None,
            ipv4=None,
        )
        self.interfaces = [
            NS(interface="eth0", type=InterfaceType.ETHERNET),
            self.adapter,
        ]

    async def info(self):
        return NS(interfaces=self.interfaces)

    async def interface_info(self, _interface):
        if self.slow_join:
            self.slow_join -= 1
            return NS(interface="wlan0", ipv4=None)
        return self.adapter

    async def access_points(self, _interface):
        return [NS(ssid=s, signal=50 + i) for i, s in enumerate(self.visible)]

    async def update_interface(self, interface, config):
        config = config.to_dict()
        self.updates.append((interface, config))
        if config["enabled"] and self.fail_join:
            raise SupervisorError("timeout")
        self.adapter.enabled = config["enabled"]
        self.adapter.wifi = (
            NS(ssid=config["wifi"]["ssid"]) if "wifi" in config else None
        )
        self.adapter.ipv4 = (
            NS(address=[IPv4Interface("172.24.0.2/24")]) if config["enabled"] else None
        )
        if config["enabled"] and self.slow_join:
            raise SupervisorTimeoutError


class NewSpeakerFake(FakeSpeaker):
    """A speaker in setup mode that leaves it on commit."""

    def __init__(self):
        super().__init__()
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        numbers = self.key.public_key().public_numbers()
        self.networks = [("Nachbar", 1, 10), ("Heimnetz", 1, 20), ("Heimnetz", 1, 44)]
        self.networks.append(("Gast", 0, 5))
        self.n |= {
            "sys.info.radioId": NEW_MAC,
            "sys.info.friendlyName": "wohnzimmer",
            "sys.rsa.publicKey": f"{numbers.e:06X}:{numbers.n:X}",
        }

    def write(self, node, value):
        status = super().write(node, value)
        if node == "sys.net.commitChanges" and status == "FS_OK":
            self.online = False
            raise FsApiConnectionError("gone")
        return status

    def written(self, node):
        return [v for n, v in self.writes if n == node]


@pytest.fixture
def network(hass):
    hass.config.components.add("hassio")
    fake = FakeNetwork()
    with (
        patch.object(provisioning, "get_supervisor_client", lambda _: NS(network=fake)),
        patch.object(provisioning, "CONTACT_DELAY", 0),
    ):
        yield fake


@pytest.fixture
def new_speaker(speaker):
    fake = speaker.others[SETUP_HOST] = NewSpeakerFake()
    return fake


@pytest.fixture
def find():
    with patch(f"{COMPONENT}.config_flow.async_find_speaker") as mock:
        mock.return_value = "1.2.3.5"
        yield mock


async def settle(hass, result):
    """Follow the progress steps like the frontend does."""
    while result["type"] in ("progress", "progress_done"):
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def step(hass, result, data=None):
    return await settle(
        hass,
        await hass.config_entries.flow.async_configure(result["flow_id"], data or {}),
    )


async def start(hass, choice="setup"):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == "menu"
    return await step(hass, result, {"next_step_id": choice})


HOME = {"ssid": "Heimnetz", "password": "gehe im+Wört&r", "name": "Küche"}


async def test_manual_setup(hass, entry, speaker, network, new_speaker, find, caplog):
    speaker.n["sys.net.wlan.connectedSSID"] = "Gast".encode().hex()
    result = await start(hass)
    assert result["step_id"] == "setup_pick"
    result = await step(hass, result, {"ssid": SSID})
    assert result["step_id"] == "setup_wifi", result
    assert network.updates[0] == (
        "wlan0",
        {
            "enabled": True,
            "ipv4": {"method": "auto"},
            "ipv6": {"method": "disabled"},
            "wifi": {"mode": "infrastructure", "ssid": SSID},
        },
    )
    fields = {str(k): k for k in result["data_schema"].schema}
    # The network of the speaker that is already configured.
    assert fields["ssid"].description["suggested_value"] == "Gast"
    assert fields["name"].description["suggested_value"] == "wohnzimmer"

    result = await step(hass, result, HOME | {"password": "kurz"})
    assert result["errors"] == {"password": "password_length"}
    assert not new_speaker.writes

    result = await step(hass, result, HOME)
    assert result["type"] == "create_entry", result
    assert result["title"] == "Küche"
    assert result["data"] == {"host": "1.2.3.5", "pin": "1234"}
    assert result["result"].unique_id == NEW_MAC
    # The strongest access point of the chosen network, not the first one.
    assert new_speaker.written("sys.net.wlan.selectAP") == ["2"]
    assert new_speaker.n["sys.info.friendlyName"] == "Küche"
    secret = new_speaker.written("sys.net.wlan.setPassphrase")[0]
    assert (
        new_speaker.key.decrypt(bytes.fromhex(secret), padding.PKCS1v15())
        == HOME["password"].encode()
    )
    assert [n for n, _ in new_speaker.writes][-1] == "sys.net.commitChanges"
    assert network.updates[-1] == ("wlan0", {"enabled": False})
    assert network.adapter.enabled is False
    assert HOME["password"] not in caplog.text


async def test_wrong_password_then_retry(hass, network, new_speaker, find):
    find.side_effect = ProvisioningError("not_found")
    result = await step(hass, await start(hass), {"ssid": SSID})
    result = await step(hass, result, HOME)
    assert result["step_id"] == "setup_not_found"
    assert network.adapter.enabled is False
    result = await step(hass, result, {"next_step_id": "setup_apply"})
    assert result["step_id"] == "setup_not_found"
    assert len(new_speaker.written("sys.net.commitChanges")) == 1

    new_speaker.online = True  # it blinks again
    find.side_effect = None
    result = await step(hass, result, {"next_step_id": "setup_connect"})
    assert result["step_id"] == "setup_wifi"
    fields = {str(k): k for k in result["data_schema"].schema}
    assert fields["name"].description["suggested_value"] == "Küche"
    assert not (fields["password"].description or {}).get("suggested_value")
    result = await step(hass, result, HOME)
    assert result["type"] == "create_entry"
    assert len(new_speaker.written("sys.net.commitChanges")) == 2


async def test_rejected_settings_and_open_network(hass, network, new_speaker, find):
    new_speaker.reject.add("sys.net.wlan.setPassphrase")
    result = await step(hass, await start(hass), {"ssid": SSID})
    result = await step(hass, result, HOME)
    assert result["step_id"] == "setup_wifi"
    assert result["errors"] == {"base": "setup_rejected"}
    assert network.adapter.enabled is True
    result = await step(hass, result, {"ssid": "Gast", "name": "Küche"})
    assert result["type"] == "create_entry"
    assert len(new_speaker.written("sys.net.wlan.setPassphrase")) == 1


async def test_slow_join(hass, network, new_speaker):
    network.slow_join = 10
    result = await step(hass, await start(hass), {"ssid": SSID})
    assert result["step_id"] == "setup_wifi"
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()
    assert network.adapter.enabled is False


async def test_closing_the_dialog_releases_the_wifi(hass, network, new_speaker):
    result = await step(hass, await start(hass), {"ssid": SSID})
    assert network.adapter.enabled is True
    other = await start(hass)
    assert other["type"] == "abort" and other["reason"] == "already_in_progress"
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()
    assert network.adapter.enabled is False
    assert (await start(hass))["step_id"] == "setup_pick"


async def test_forgotten_dialog(hass, network, new_speaker, find, freezer):
    result = await step(hass, await start(hass), {"ssid": SSID})
    freezer.tick(provisioning.RELEASE_DELAY + 1)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert network.adapter.enabled is False
    result = await step(hass, result, HOME)  # joins again by itself
    assert result["type"] == "create_entry"
    assert network.adapter.enabled is False


async def test_adapter_rules(hass, network, new_speaker):
    network.visible = ["Heimnetz"]
    result = await start(hass)
    assert result["step_id"] == "setup_none"
    network.visible = [SSID]
    result = await step(hass, result, {"next_step_id": "setup"})
    assert result["step_id"] == "setup_pick"
    network.fail_join = True
    result = await step(hass, result, {"ssid": SSID})
    assert result["reason"] == "cannot_join"
    assert network.updates[-1][1] == {"enabled": False}
    network.fail_join = False

    network.adapter.enabled, network.adapter.wifi = True, NS(ssid="Heimnetz")
    count = len(network.updates)
    assert (await start(hass))["reason"] == "wifi_in_use"
    assert len(network.updates) == count, "an adapter in use must not be touched"

    network.adapter.wifi = NS(ssid=SSID)  # left over from an interrupted setup
    assert (await start(hass))["step_id"] == "setup_pick"
    assert network.updates[-1][1] == {"enabled": False}

    network.interfaces.pop()
    assert (await start(hass))["reason"] == "no_wifi"


async def test_discovery(hass, network, new_speaker, find, freezer):
    async_setup_discovery(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    def flows():
        return hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    async def scan():
        freezer.tick(SCAN_INTERVAL)
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    assert [f["step_id"] for f in flows()] == ["setup_confirm"]
    await scan()
    assert len(flows()) == 1
    network.visible = []
    await scan()
    assert len(flows()) == 1  # one miss is not enough
    await scan()
    assert not flows()
    network.visible = [SSID]
    await scan()
    [flow] = flows()
    assert flow["context"]["title_placeholders"]["name"] == "Baggen Vinyl Black 12:ab"
    result = await step(hass, flow)
    assert result["step_id"] == "setup_wifi"
    await scan()  # must not disturb the running setup
    assert network.adapter.enabled is True
    result = await step(hass, result, HOME)
    assert result["type"] == "create_entry"


async def test_moved_speaker_gets_new_address(hass, entry, network, new_speaker, find):
    new_speaker.n["sys.info.radioId"] = MAC
    result = await step(hass, await start(hass), {"ssid": SSID})
    result = await step(hass, result, HOME)
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == "1.2.3.5"


def test_encrypt_rejects_bad_key():
    for key in ("", "None", "010001", "010001:XYZ"):
        with pytest.raises(ProvisioningError):
            provisioning.encrypt_passphrase(key, "12345678")


async def test_no_supervisor_goes_to_address(hass, speaker):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == "form" and result["step_id"] == "address"
