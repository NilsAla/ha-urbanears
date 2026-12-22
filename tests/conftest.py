"""A simulated Baggen, with the replies recorded from a real one."""

import re
from unittest.mock import patch
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.urbanears_connected.api import (
    FsApi,
    FsApiAuthError,
    FsApiConnectionError,
)

DOMAIN = "urbanears_connected"
MAC = "30:58:90:00:00:01"
MODES = [
    "AUXIN",
    "Airplay",
    "Audsync",
    "Google Cast",
    "Bluetooth",
    "IR",
    "Spotify",
    "Standby",
]
SELECTABLE = {"AUXIN", "Bluetooth", "IR", "Spotify"}
EQ = ["My EQ", "Normal", "Flat", "Jazz", "Rock", "Movie", "Classic", "Pop", "News"]
TREE = {
    (): [("My Favourites", 0), ("Local Germany", 0), ("Stations", 0), ("Help", 0)],
    (0,): [],
    (3,): [],
    (1,): [(f"Sender {i}", 1) for i in range(250)],
    (2,): [("Location", 0), ("Search stations", 2)],
    (2, 1): [("1LIVE", 0), ("1LIVE DIGGI & Co", 1)],
    (2, 1, 0): [("1LIVE", 1), ("Podcasts", 0)],
}


class FakeSpeaker:
    def __init__(self):
        self.online, self.pin, self.writes, self.nav, self.requests = (
            True,
            "1234",
            [],
            None,
            [],
        )
        self.reject = set()
        self.page_timeouts = 1  # how often the second block of a long list times out
        self.presets = {}
        self.networks = []
        self.lan = [self]  # all speakers that share the Multi group
        self.outdated = 0  # how many looks at the others still show an old leader
        self.slow = 1  # how many looks it takes to notice that a leader left
        self.n = {
            "sys.power": 1,
            "sys.mode": 6,
            "sys.audio.volume": 10,
            "sys.audio.mute": 0,
            "sys.audio.eqPreset": 0,
            "sys.audio.eqCustom.param0": 0,
            "sys.audio.eqCustom.param1": 2,
            "play.status": 0,
            "play.caps": 2509,
            "play.position": 0,
            "play.shuffle": 0,
            "play.repeat": 0,
            "play.info.name": "",
            "play.info.text": "",
            "play.info.artist": "",
            "play.info.album": "",
            "play.info.graphicUri": "",
            "play.info.duration": 0,
            "nav.preset.currentPreset": 0xFFFFFFFF,
            "bluetooth.discoverableState": 0,
            "multiroom.device.transportOptimisation": 0,
            "multiroom.group.state": 0,
            "multiroom.group.id": "",
            "sys.info.friendlyName": "Baggen Test",
            "sys.info.radioId": MAC,
            "sys.info.modelName": "Baggen",
            "sys.info.version": "ns-mmi-FS5332-0000-0002_1.3.26-75",
            "sys.info.serialNumber": "1",
            "sys.caps.volumeSteps": 33,
            "play.addPresetStatus": 0,
        }

    def value(self, node):
        if node == "nav.status":
            return 1 if self.nav is not None and self.n["sys.mode"] == 5 else 3
        if node == "nav.numItems":
            return len(TREE[self.nav])
        return self.n.get(node)

    @staticmethod
    def typed(v):
        return (
            f"<c8_array>{escape(v)}</c8_array>"
            if isinstance(v, str)
            else f"<u32>{v}</u32>"
        )

    def play(self, name):
        self.n.update(
            {
                "play.status": 2,
                "play.caps": 2050,
                "play.info.name": name,
                "play.info.text": "Mehr Musik",
            }
        )

    def write(self, node, value):
        self.writes.append((node, value))
        if node in self.reject:
            return "FS_FAIL"
        if node == "nav.state":
            self.nav = () if value == "1" else None
        elif node == "nav.action.navigate":
            key = int(value)
            self.nav = self.nav[:-1] if key == 0xFFFFFFFF else (*self.nav, key)
        elif node == "nav.action.selectItem":
            self.play(TREE[self.nav][int(value)][0])
        elif node == "nav.action.selectPreset":
            self.n.update({"sys.mode": 5, "nav.preset.currentPreset": int(value)})
            self.play(self.presets[int(value)])
        elif node == "nav.preset.delete":
            self.presets.pop(int(value), None)
        elif node == "play.addPreset":
            self.presets[int(value)] = self.n["play.info.name"]
        elif node == "play.control":
            self.n["play.status"] = {0: 0, 1: 2, 2: 3}.get(int(value), 2)
        elif node == "sys.audio.mute" and int(value) == self.n[node]:
            return "FS_FAIL"
        elif node == "sys.power":
            self.n[node] = int(value)
            self.n["sys.mode"] = 6 if value == "1" else 7
        elif node == "multiroom.singlegroup.state":
            return self.switch_multi(value == "1")
        elif node == "multiroom.group.state":
            for other in self.lan:
                if other.n[node] == 2:
                    other.n[node] = 1
            self.n[node] = int(value)
        elif node == "nav.searchTerm":
            self.term = value
        elif isinstance(self.n.get(node), int):
            self.n[node] = int(value)
        else:
            self.n[node] = value
        return "FS_OK"

    def switch_multi(self, multi):
        """The first speaker leads; the others stay when the leader leaves."""
        if (self.n["multiroom.group.state"] != 0) == multi:
            return "FS_FAIL"
        if self.n["multiroom.group.state"] == 2:
            for other in self.lan:
                other.outdated = 0 if other is self else other.slow
        led = self.outdated > 0 or any(s.n["multiroom.group.state"] == 2 for s in self.lan)
        if multi:
            self.outdated = 0
        role = (1 if led else 2) if multi else 0
        self.n["multiroom.group.state"] = role
        self.n["multiroom.group.id"] = "multi" if multi else ""
        self.n["sys.mode"] = 2 if role == 1 else 6
        return "FS_OK"

    def rows(self, node):
        f = lambda **kw: "".join(
            f'<field name="{k}">{self.typed(v)}</field>' for k, v in kw.items()
        )
        if node == "sys.caps.validModes":
            return [f(id=m, selectable=int(m in SELECTABLE), label=m) for m in MODES]
        if node == "multiroom.device.listAll":
            others = [s.n["multiroom.group.state"] for s in self.lan if s is not self]
            if self.outdated:
                self.outdated -= 1
                others[0] = 2
            return [f(friendlyname="x", grouprole=role) for role in others]
        if node == "sys.caps.eqPresets":
            return [f(label=e) for e in EQ]
        if node == "sys.caps.eqBands":
            return [f(label=b, min=-6, max=6) for b in ("Bass", "Treble")]
        if node == "sys.net.wlan.scanList":
            return [
                f'<field name="ssid"><array>{ssid.encode().hex()}</array></field>'
                + f(privacy=privacy, wpscapability=0, rssi=rssi)
                for ssid, privacy, rssi in self.networks
            ]
        if node == "nav.presets":
            return [
                f(name=self.presets.get(i, ""), type="IR", artworkurl="")
                for i in range(20)
            ]
        return [f(name=n, type=t, subtype=0) for n, t in TREE[self.nav]]

    async def fetch(self, path):
        self.requests.append(path)
        op, _, query = path.partition("?")
        args = parse_qsl(query, keep_blank_values=True)
        a = dict(args)
        if not self.online:
            raise FsApiConnectionError("offline")
        if a["pin"] != self.pin:
            raise FsApiAuthError("pin")
        kind, *rest = op.replace("netRemote.", "").split("/")
        if kind == "GET_MULTIPLE":
            nodes = re.findall("node=([^&]+)", query)
            if sum(len(n) + 6 for n in nodes) > 400:
                raise FsApiConnectionError("empty reply")
            out = ""
            for n in nodes:
                v = self.value(n.removeprefix("netRemote."))
                out += (
                    f"<fsapiResponse><node>{n}</node>"
                    + (
                        "<status>FS_NODE_BLOCKED</status>"
                        if v is None
                        else f"<status>FS_OK</status><value>{self.typed(v)}</value>"
                    )
                    + "</fsapiResponse>"
                )
            return f"<fsapiGetMultipleResponse>{out}</fsapiGetMultipleResponse>"
        if kind == "SET":
            return f"<fsapiResponse><status>{self.write(rest[0], a['value'])}</status></fsapiResponse>"
        if kind == "GET":
            v = self.value(rest[0])
            return f"<fsapiResponse><status>FS_OK</status><value>{self.typed(v)}</value></fsapiResponse>"
        rows, start, count = self.rows(rest[0]), int(rest[1]) + 1, int(a["maxItems"])
        if start >= 100 and self.page_timeouts:
            self.page_timeouts -= 1
            return "<fsapiResponse><status>FS_TIMEOUT</status></fsapiResponse>"
        if start >= len(rows):
            return "<fsapiResponse><status>FS_LIST_END</status></fsapiResponse>"
        body = "".join(
            f'<item key="{i}">{r}</item>'
            for i, r in list(enumerate(rows))[start : start + count]
        )
        end = "<listend/>" if start + count >= len(rows) else ""
        return f"<fsapiResponse><status>FS_OK</status>{body}{end}</fsapiResponse>"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


@pytest.fixture
def speaker():
    fake = FakeSpeaker()

    fake.others = {}  # further speakers by address

    async def fetch(self, path):
        return await fake.others.get(self.host, fake).fetch(path)

    with patch.object(FsApi, "_fetch", fetch):
        yield fake


@pytest.fixture
async def entry(hass, speaker):
    e = MockConfigEntry(
        domain=DOMAIN,
        title="Baggen",
        unique_id=MAC,
        data={"host": "1.2.3.4", "pin": "1234"},
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e
