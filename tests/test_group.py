"""Tests of the Multi group with several simulated speakers."""

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import DOMAIN, FakeSpeaker

A, B, C = (f"media_player.{name}" for name in ("baggen", "kitchen", "bath"))


@pytest.fixture
async def trio(hass, entry, speaker):
    """Three speakers in one network, by their player."""
    speakers, entries = {A: speaker}, [entry]
    for number, player in ((2, B), (3, C)):
        fake = FakeSpeaker()
        mac = f"30:58:90:00:00:0{number}"
        fake.n["sys.info.radioId"] = mac
        fake.lan = speaker.lan
        speaker.lan.append(fake)
        speaker.others[f"1.2.3.{number}"] = fake
        other = MockConfigEntry(
            domain=DOMAIN,
            title=player.partition(".")[2].title(),
            unique_id=mac,
            data={"host": f"1.2.3.{number}", "pin": "1234"},
        )
        other.add_to_hass(hass)
        assert await hass.config_entries.async_setup(other.entry_id)
        speakers[player] = fake
        entries.append(other)
    await hass.async_block_till_done()
    speakers["entries"] = entries
    return speakers


async def refresh(hass, trio):
    for entry in trio["entries"]:
        await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def join(hass, trio, leader, *members):
    await hass.services.async_call(
        "media_player",
        "join",
        {"entity_id": leader, "group_members": list(members)},
        blocking=True,
    )
    await refresh(hass, trio)


async def unjoin(hass, trio, player):
    await hass.services.async_call(
        "media_player", "unjoin", {"entity_id": player}, blocking=True
    )
    await refresh(hass, trio)


def members(hass, player):
    return hass.states.get(player).attributes.get("group_members")


def roles(trio):
    return [trio[p].n["multiroom.group.state"] for p in (A, B, C)]


async def test_join_and_unjoin(hass, trio):
    assert members(hass, A) == []
    trio[B].n.update({"sys.power": 0, "sys.mode": 7})
    await join(hass, trio, C, C, B)  # naming the leader as a member is harmless
    assert roles(trio) == [0, 1, 2] and trio[B].n["sys.power"] == 1
    # the leader comes first, and every member shows the same group
    assert members(hass, B) == members(hass, C) == [C, B] and members(hass, A) == []
    assert hass.states.get(B).attributes["source"] == "Multiroom"

    await join(hass, trio, C, A, B)
    assert roles(trio) == [1, 1, 2] and members(hass, A) == [C, A, B]
    await unjoin(hass, trio, B)
    assert roles(trio) == [1, 0, 2] and members(hass, C) == [C, A]
    await unjoin(hass, trio, B)  # already alone
    await unjoin(hass, trio, C)  # nobody may be left without a leader
    assert roles(trio) == [0, 0, 0] and members(hass, A) == []


async def test_new_leader_replaces_group(hass, trio):
    await join(hass, trio, A, B)
    await join(hass, trio, C, B)
    assert roles(trio) == [0, 1, 2] and members(hass, C) == [C, B]
    # joining as a member first would have stopped the music
    assert ("multiroom.group.state", "2") not in trio[C].writes


async def test_member_can_add_others(hass, trio):
    await join(hass, trio, A, B)
    await join(hass, trio, B, A, C)
    assert roles(trio) == [2, 1, 1] and members(hass, B) == [A, C, B]


async def test_group_whose_leader_left(hass, trio):
    await join(hass, trio, A, B)
    trio[B].slow = 99  # never notices, so it has to take the lead
    trio[A].switch_multi(False)  # the knob on the speaker
    await refresh(hass, trio)
    assert members(hass, A) == [] and members(hass, B) == [B]
    await join(hass, trio, B, C)
    assert roles(trio) == [0, 2, 1] and members(hass, B) == [B, C]
    assert ("multiroom.group.state", "2") in trio[B].writes


async def test_other_players_follow_a_change(hass, trio):
    """A change read from one speaker shows up on the others at once."""
    await join(hass, trio, A, B)
    trio[B].switch_multi(False)
    await trio["entries"][1].runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert members(hass, A) == [A]


async def test_errors(hass, trio):
    with pytest.raises(ServiceValidationError, match="media_player.tv"):
        await join(hass, trio, A, "media_player.tv")
    assert roles(trio) == [0, 0, 0]
    trio[C].online = False  # not involved, so it must not get in the way
    await join(hass, trio, A, B)
    assert roles(trio)[:2] == [2, 1]
    with pytest.raises(HomeAssistantError, match="does not answer"):
        await join(hass, trio, A, C)
    trio[B].reject.add("multiroom.singlegroup.state")
    with pytest.raises(HomeAssistantError, match="rejected"):
        await unjoin(hass, trio, B)
