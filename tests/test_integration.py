"""Tests against the simulated speaker."""

from datetime import timedelta
from ipaddress import ip_address
import json
from pathlib import Path

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import DOMAIN, MAC

MP = "media_player.baggen"


async def refresh(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    return hass.states.get(MP)


async def call(hass, entry, name, domain="media_player", target=MP, **data):
    await hass.services.async_call(
        domain, name, {"entity_id": target, **data}, blocking=True
    )
    return await refresh(hass, entry)


async def test_entities(hass, entry):
    s = hass.states.get(MP)
    assert s.state == "idle"
    assert s.attributes["source"] == "Spotify"
    assert s.attributes["source_list"] == [
        "AUX",
        "Bluetooth",
        "Internet Radio",
        "Spotify",
    ]
    assert (
        s.attributes["sound_mode"] == "My EQ"
        and len(s.attributes["sound_mode_list"]) == 9
    )
    assert s.attributes["volume_level"] == 10 / 32
    ids = {
        e.entity_id
        for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN
    }
    assert len(ids) == 7, ids
    assert hass.states.get("number.baggen_treble").state == "2"


async def test_volume_mute_power(hass, entry, speaker):
    s = await call(hass, entry, "volume_set", volume_level=0.5)
    assert speaker.n["sys.audio.volume"] == 16
    await call(hass, entry, "volume_up")
    assert speaker.n["sys.audio.volume"] == 17
    speaker.n["sys.audio.volume"] = 0
    await call(hass, entry, "volume_down")
    assert speaker.n["sys.audio.volume"] == 0
    await call(hass, entry, "volume_mute", is_volume_muted=False)  # no-op must not fail
    s = await call(hass, entry, "volume_mute", is_volume_muted=True)
    assert s.attributes["is_volume_muted"] is True
    s = await call(hass, entry, "turn_off")
    assert s.state == "off" and "source" not in s.attributes
    s = await call(hass, entry, "select_source", source="AUX")
    assert s.state == "on" and speaker.n["sys.mode"] == 0


async def test_eq(hass, entry, speaker):
    s = await call(hass, entry, "select_sound_mode", sound_mode="Rock")
    assert s.attributes["sound_mode"] == "Rock"
    s = await call(hass, entry, "set_value", "number", "number.baggen_bass", value=-3)
    assert s.attributes["sound_mode"] == "My EQ"
    assert speaker.n["sys.audio.eqCustom.param0"] == -3
    assert speaker.n["sys.audio.eqCustom.param1"] == 2


async def test_spotify_metadata(hass, entry, speaker):
    speaker.n.update(
        {
            "play.status": 2,
            "play.info.name": "Song",
            "play.info.artist": "Band",
            "play.info.duration": 200000,
            "play.position": 5000,
        }
    )
    s = await refresh(hass, entry)
    assert s.state == "playing" and s.attributes["media_artist"] == "Band"
    assert s.attributes["media_duration"] == 200 and s.attributes["media_position"] == 5
    await call(hass, entry, "media_pause")
    assert hass.states.get(MP).state == "paused"
    await call(hass, entry, "shuffle_set", shuffle=True)
    await call(hass, entry, "repeat_set", repeat="all")
    await call(hass, entry, "media_seek", seek_position=30)
    assert (
        speaker.n["play.shuffle"] == 1
        and speaker.n["play.repeat"] == 1
        and speaker.n["play.position"] == 30000
    )


async def test_station_and_presets(hass, entry, speaker):
    with pytest.raises(ServiceValidationError):
        await call(hass, entry, "save_preset", DOMAIN, slot=1)
    s = await call(
        hass,
        entry,
        "play_media",
        media_content_type="station",
        media_content_id="1LIVE & mehr",
    )
    assert speaker.term == "1LIVE & mehr"
    assert s.state == "playing" and s.attributes["media_title"] == "1LIVE DIGGI & Co"
    assert s.attributes["media_artist"] == "Mehr Musik"
    n = len(speaker.writes)
    await call(hass, entry, "media_play")  # would stop a playing station
    assert len(speaker.writes) == n
    s = await call(hass, entry, "save_preset", DOMAIN, slot=3)
    assert speaker.presets == {2: "1LIVE DIGGI & Co"} and s.attributes["presets"] == {
        3: "1LIVE DIGGI & Co"
    }
    assert hass.states.get("select.baggen_preset").attributes["options"] == [
        "3: 1LIVE DIGGI & Co"
    ]
    await call(hass, entry, "turn_off")
    s = await call(
        hass,
        entry,
        "select_option",
        "select",
        "select.baggen_preset",
        option="3: 1LIVE DIGGI & Co",
    )
    assert s.state == "playing" and hass.states.get(
        "select.baggen_preset"
    ).state.startswith("3:")
    with pytest.raises(ServiceValidationError):
        await call(hass, entry, "play_preset", DOMAIN, slot=1)
    with pytest.raises(Exception):
        await call(hass, entry, "play_preset", DOMAIN, slot=8)
    s = await call(hass, entry, "delete_preset", DOMAIN, slot=3)
    assert s.attributes["presets"] == {} and not speaker.presets


async def test_station_with_podcasts(hass, entry, speaker):
    s = await call(
        hass,
        entry,
        "play_media",
        media_content_type="station",
        media_content_id="1live",
    )
    assert s.attributes["media_title"] == "1LIVE"


async def ws(hass, client, kind, **kw):
    await client.send_json_auto_id(
        {"type": f"media_player/{kind}", "entity_id": MP, **kw}
    )
    return await client.receive_json()


async def test_browse(hass, entry, speaker, hass_ws_client):
    c = await hass_ws_client(hass)
    root = (await ws(hass, c, "browse_media"))["result"]
    assert [x["title"] for x in root["children"]] == ["Presets", "Internet Radio"]
    radio = root["children"][1]
    r = (
        await ws(
            hass,
            c,
            "browse_media",
            media_content_id=radio["media_content_id"],
            media_content_type="channels",
        )
    )["result"]
    assert speaker.n["sys.mode"] == 5 and len(r["children"]) == 4
    r = (
        await ws(
            hass,
            c,
            "browse_media",
            media_content_id="radio/1",
            media_content_type="channels",
        )
    )["result"]
    assert len(r["children"]) == 200 and r["not_shown"] == 50
    speaker.page_timeouts = 99
    r = (
        await ws(
            hass,
            c,
            "browse_media",
            media_content_id="radio/1",
            media_content_type="channels",
        )
    )["result"]
    assert len(r["children"]) == 100 and r["not_shown"] == 150
    speaker.page_timeouts = 0
    s = await call(
        hass,
        entry,
        "play_media",
        media_content_type="channel",
        media_content_id=r["children"][70]["media_content_id"],
    )
    assert s.attributes["media_title"] == "Sender 70"
    found = (await ws(hass, c, "search_media", search_query="1LIVE"))["result"][
        "result"
    ]
    s = await call(
        hass,
        entry,
        "play_media",
        media_content_type="channel",
        media_content_id=found[1]["media_content_id"],
    )
    assert s.attributes["media_title"] == "1LIVE DIGGI & Co"
    # must not interrupt other playback, nor wake the speaker
    speaker.n.update({"sys.mode": 6, "play.status": 2})
    await refresh(hass, entry)
    assert not (
        await ws(
            hass,
            c,
            "browse_media",
            media_content_id="radio",
            media_content_type="channels",
        )
    )["success"]
    assert speaker.n["sys.mode"] == 6
    await call(hass, entry, "turn_off")
    assert not (
        await ws(
            hass,
            c,
            "browse_media",
            media_content_id="radio",
            media_content_type="channels",
        )
    )["success"]
    assert speaker.n["sys.power"] == 0
    with pytest.raises(ServiceValidationError):
        await call(
            hass,
            entry,
            "play_media",
            media_content_type="music",
            media_content_id="http://x/y.mp3",
        )


async def test_other_entities(hass, entry, speaker):
    await call(hass, entry, "press", "button", "button.baggen_bluetooth_pairing")
    assert speaker.n["sys.mode"] == 4 and speaker.n["bluetooth.discoverableState"] == 1
    await call(
        hass, entry, "turn_on", "switch", "switch.baggen_optimise_multiroom_stream"
    )
    assert speaker.n["multiroom.device.transportOptimisation"] == 1
    await call(
        hass,
        entry,
        "set_value",
        "text",
        "text.baggen_speaker_name",
        value="Küche & Bad+1",
    )
    assert hass.states.get("text.baggen_speaker_name").state == "Küche & Bad+1"


async def test_errors_and_recovery(hass, entry, speaker):
    speaker.reject.add("sys.audio.volume")
    with pytest.raises(HomeAssistantError, match="rejected"):
        await call(hass, entry, "volume_set", volume_level=0.1)
    speaker.online = False
    assert (await refresh(hass, entry)).state == "unavailable"
    speaker.online = True
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(MP).state == "idle"
    speaker.pin = "9"
    await refresh(hass, entry)
    flow = hass.config_entries.flow.async_progress()[0]
    assert flow["step_id"] == "reauth_confirm"
    r = await hass.config_entries.flow.async_configure(flow["flow_id"], {"pin": "9"})
    assert r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data["pin"] == "9" and hass.states.get(MP).state == "idle"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_flows(hass, speaker):
    init = hass.config_entries.flow.async_init
    r = await init(DOMAIN, context={"source": "user"})
    conf = hass.config_entries.flow.async_configure
    r = await conf(r["flow_id"], {"host": "1.1.1.1", "pin": "0"})
    assert r["errors"] == {"base": "invalid_auth"}
    speaker.online = False
    r = await conf(r["flow_id"], {"host": "1.1.1.1", "pin": "1234"})
    assert r["errors"] == {"base": "cannot_connect"}
    speaker.online = True
    zc = ZeroconfServiceInfo(
        ip_address=ip_address("1.1.1.2"),
        ip_addresses=[ip_address("1.1.1.2")],
        port=8009,
        hostname="x.local.",
        type="_googlecast._tcp.local.",
        name="Baggen-XL-1._googlecast._tcp.local.",
        properties={},
    )
    z = await init(DOMAIN, context={"source": "zeroconf"}, data=zc)
    assert z["step_id"] == "confirm"
    r = await conf(r["flow_id"], {"host": "1.1.1.1", "pin": "1234"})
    assert r["type"] == "create_entry" and r["title"] == "Baggen Test"
    entry = r["result"]
    assert entry.unique_id == MAC
    r = await init(DOMAIN, context={"source": "zeroconf"}, data=zc)
    assert r["reason"] == "already_configured" and entry.data["host"] == "1.1.1.2"
    r = await init(
        DOMAIN,
        context={"source": "dhcp"},
        data=DhcpServiceInfo(
            ip="1.1.1.3", hostname="x", macaddress=MAC.replace(":", "")
        ),
    )
    assert r["reason"] == "already_configured" and entry.data["host"] == "1.1.1.3"
    r = await init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    r = await conf(r["flow_id"], {"host": "1.1.1.4", "pin": "1234"})
    assert r["reason"] == "reconfigure_successful" and entry.data["host"] == "1.1.1.4"
    await hass.async_block_till_done()


async def test_diagnostics(hass, entry):
    from custom_components.urbanears_connected.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    d = await async_get_config_entry_diagnostics(hass, entry)
    json.dumps(d)
    assert MAC not in json.dumps(d["info"])


def test_translations_match():
    base = Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"

    def keys(d, p=""):
        return {
            k
            for a, b in d.items()
            for k in (keys(b, f"{p}{a}.") if isinstance(b, dict) else {p + a})
        }

    assert keys(json.loads((base / "en.json").read_text())) == keys(
        json.loads((base / "de.json").read_text())
    )
