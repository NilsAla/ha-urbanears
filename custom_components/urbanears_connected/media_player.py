"""Media player of Urbanears Connected speakers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from enum import IntFlag
from typing import Any

from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature as Feature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
    SearchMedia,
    SearchMediaQuery,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import FsApiConnectionError, FsApiError
from .browse_media import RadioPath, async_browse, async_search, parse_preset
from .const import (
    DOMAIN,
    GROUP_LEADER,
    GROUP_MEMBER,
    GROUP_SOLO,
    MODE_AUX,
    MODE_RADIO,
    SIGNAL_GROUP_CHANGED,
)
from .coordinator import UrbanearsConfigEntry, UrbanearsCoordinator
from .entity import UrbanearsEntity

PARALLEL_UPDATES = 1

MEDIA_TYPE_STATION = "station"

CONTROL_STOP = 0
CONTROL_PLAY = 1
CONTROL_PAUSE = 2
CONTROL_NEXT = 3
CONTROL_PREVIOUS = 4

STATES = {
    1: MediaPlayerState.BUFFERING,
    2: MediaPlayerState.PLAYING,
    3: MediaPlayerState.PAUSED,
    4: MediaPlayerState.BUFFERING,
}
REPEAT_MODES = {0: RepeatMode.OFF, 1: RepeatMode.ALL, 2: RepeatMode.ONE}


class PlayCaps(IntFlag):
    """What the current source allows."""

    PAUSE = 1
    STOP = 2
    NEXT = 4
    PREVIOUS = 8
    SHUFFLE = 64
    REPEAT = 128
    SEEK = 256
    ADD_PRESET = 2048
    REPEAT_ONE = 65536


BASE_FEATURES = (
    Feature.TURN_ON
    | Feature.TURN_OFF
    | Feature.VOLUME_SET
    | Feature.VOLUME_STEP
    | Feature.VOLUME_MUTE
    | Feature.SELECT_SOURCE
    | Feature.PLAY_MEDIA
    | Feature.BROWSE_MEDIA
    | Feature.SEARCH_MEDIA
    | Feature.GROUPING
)
CAPS_TO_FEATURES = {
    PlayCaps.PAUSE: Feature.PLAY | Feature.PAUSE,
    PlayCaps.STOP: Feature.PLAY | Feature.STOP,
    PlayCaps.NEXT: Feature.NEXT_TRACK,
    PlayCaps.PREVIOUS: Feature.PREVIOUS_TRACK,
    PlayCaps.SHUFFLE: Feature.SHUFFLE_SET,
    PlayCaps.REPEAT: Feature.REPEAT_SET,
    PlayCaps.REPEAT_ONE: Feature.REPEAT_SET,
    PlayCaps.SEEK: Feature.SEEK,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UrbanearsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the media player."""
    async_add_entities([UrbanearsMediaPlayer(entry.runtime_data)])


class UrbanearsMediaPlayer(UrbanearsEntity, MediaPlayerEntity):
    """The speaker."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_media_content_type = MediaType.MUSIC

    def __init__(self, coordinator: UrbanearsCoordinator) -> None:
        """Initialize the media player."""
        super().__init__(coordinator, None)
        info = coordinator.info
        self._attr_volume_step = 1 / info.max_volume
        self._sources = {m.name: m.id for m in info.modes.values() if m.selectable}
        self._attr_source_list = list(self._sources)
        self._attr_sound_mode_list = list(info.eq_presets.values())
        self._position_updated_at: datetime | None = None
        self._update_position()
        self._group = self._group_state

    async def async_added_to_hass(self) -> None:
        """Follow the group changes of the other speakers."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_GROUP_CHANGED, self.async_write_ha_state
            )
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle new data."""
        self._update_position()
        super()._handle_coordinator_update()
        if self._group != (group := self._group_state):
            self._group = group
            async_dispatcher_send(self.hass, SIGNAL_GROUP_CHANGED)

    def _update_position(self) -> None:
        """Remember when the position was read."""
        self._position_updated_at = (
            dt_util.utcnow() if self.media_position is not None else None
        )

    # State

    @property
    def _caps(self) -> PlayCaps:
        """Return what the current source allows."""
        if not self.coordinator.is_on:
            return PlayCaps(0)
        return PlayCaps(self.coordinator.int_value("play.caps") or 0)

    @property
    def _is_radio(self) -> bool:
        """Return if the internet radio is active."""
        mode = self.coordinator.mode
        return mode is not None and mode.id == MODE_RADIO

    @property
    def supported_features(self) -> Feature:
        """Return what can be controlled right now."""
        features = BASE_FEATURES
        if self.coordinator.info.eq_presets:
            features |= Feature.SELECT_SOUND_MODE
        caps = self._caps
        for cap, feature in CAPS_TO_FEATURES.items():
            if caps & cap:
                features |= feature
        return features

    @property
    def state(self) -> MediaPlayerState:
        """Return the playback state."""
        if not self.coordinator.is_on:
            return MediaPlayerState.OFF
        status = self.coordinator.int_value("play.status")
        if state := STATES.get(status or 0):
            return state
        # The speaker cannot know what a device on the AUX input does.
        mode = self.coordinator.mode
        if mode and mode.id == MODE_AUX:
            return MediaPlayerState.ON
        return MediaPlayerState.IDLE

    def _playing_text(self, node: str) -> str | None:
        """Return a text about what is playing."""
        return self.coordinator.text_value(node) if self.coordinator.is_on else None

    @property
    def volume_level(self) -> float | None:
        """Return the volume."""
        volume = self.coordinator.int_value("sys.audio.volume")
        return None if volume is None else volume / self.coordinator.info.max_volume

    @property
    def is_volume_muted(self) -> bool | None:
        """Return if the speaker is muted."""
        mute = self.coordinator.int_value("sys.audio.mute")
        return None if mute is None else mute == 1

    @property
    def source(self) -> str | None:
        """Return the input."""
        mode = self.coordinator.mode
        return mode.name if mode and self.coordinator.is_on else None

    @property
    def sound_mode(self) -> str | None:
        """Return the equalizer preset."""
        key = self.coordinator.int_value("sys.audio.eqPreset")
        return None if key is None else self.coordinator.info.eq_presets.get(key)

    @property
    def media_title(self) -> str | None:
        """Return the track or station."""
        return self._playing_text("play.info.name")

    @property
    def media_artist(self) -> str | None:
        """Return the artist; a station sends a text instead."""
        artist = self._playing_text("play.info.artist")
        if artist is None and self._is_radio:
            return self._playing_text("play.info.text")
        return artist

    @property
    def media_album_name(self) -> str | None:
        """Return the album."""
        return self._playing_text("play.info.album")

    @property
    def media_channel(self) -> str | None:
        """Return the station."""
        return self._playing_text("play.info.name") if self._is_radio else None

    @property
    def media_image_url(self) -> str | None:
        """Return the cover."""
        return self._playing_text("play.info.graphicUri")

    @property
    def media_duration(self) -> int | None:
        """Return the length in seconds."""
        if not self.coordinator.is_on:
            return None
        return (self.coordinator.int_value("play.info.duration") or 0) // 1000 or None

    @property
    def media_position(self) -> int | None:
        """Return the position in seconds."""
        if self.media_duration is None:
            return None
        return (self.coordinator.int_value("play.position") or 0) // 1000

    @property
    def media_position_updated_at(self) -> datetime | None:
        """Return when the position was read."""
        return self._position_updated_at

    @property
    def shuffle(self) -> bool | None:
        """Return if shuffle is active."""
        if not self._caps & PlayCaps.SHUFFLE:
            return None
        return self.coordinator.int_value("play.shuffle") == 1

    @property
    def repeat(self) -> RepeatMode | None:
        """Return the repeat mode."""
        if not self._caps & (PlayCaps.REPEAT | PlayCaps.REPEAT_ONE):
            return None
        return REPEAT_MODES.get(self.coordinator.int_value("play.repeat") or 0)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the stored presets for dashboards and automations."""
        return {
            "presets": {
                slot + 1: preset["name"]
                for slot, preset in sorted(self.coordinator.presets.items())
            }
        }

    # Group

    @property
    def _group_state(self) -> tuple[bool, int, str | None]:
        """Return what the other speakers need to know to list the group."""
        coordinator = self.coordinator
        return (
            coordinator.last_update_success,
            coordinator.group_role,
            coordinator.group_id,
        )

    def _speakers(self) -> dict[str, UrbanearsCoordinator]:
        """Return all speakers in Home Assistant by the entity id of their player."""
        registry = er.async_get(self.hass)
        speakers = {}
        entry: UrbanearsConfigEntry
        for entry in self.hass.config_entries.async_loaded_entries(DOMAIN):
            entity_id = registry.async_get_entity_id(
                MEDIA_PLAYER_DOMAIN, DOMAIN, format_mac(entry.runtime_data.info.mac)
            )
            if entity_id:
                speakers[entity_id] = entry.runtime_data
        return speakers

    @property
    def group_members(self) -> list[str]:
        """Return the players in the same group, the leader first."""
        if (group_id := self.coordinator.group_id) is None:
            return []
        members = [
            (speaker.group_role != GROUP_LEADER, entity_id)
            for entity_id, speaker in self._speakers().items()
            if speaker.last_update_success and speaker.group_id == group_id
        ]
        return [entity_id for _, entity_id in sorted(members)]

    @staticmethod
    async def _async_read_roles(
        speakers: list[UrbanearsCoordinator],
    ) -> dict[UrbanearsCoordinator, int]:
        """Read the current roles, leaving out speakers that do not answer."""
        roles = {}
        for speaker in speakers:
            try:
                roles[speaker] = await speaker.async_read_group_role()
            except FsApiConnectionError:
                continue
        return roles

    async def async_join_players(self, group_members: list[str]) -> None:
        """Play the same as this speaker on others."""
        speakers = self._speakers()
        for entity_id in group_members:
            if entity_id not in speakers:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="cannot_group",
                    translation_placeholders={"entity_id": entity_id},
                )
        members = [
            speakers[entity_id]
            for entity_id in dict.fromkeys(group_members)
            if speakers[entity_id] is not self.coordinator
        ]

        async def _join() -> None:
            roles = await self._async_read_roles(list(speakers.values()))
            role = roles.get(self.coordinator, GROUP_SOLO)
            if role == GROUP_SOLO or GROUP_LEADER not in roles.values():
                # The first speaker in the group leads it, so empty it before.
                # This also ends a group whose leader is gone.
                for speaker in sorted(roles, key=roles.__getitem__):
                    if roles[speaker] != GROUP_SOLO:
                        await speaker.async_set_multi(False)
                await self.coordinator.async_lead_group()
            for speaker in members:
                await speaker.async_set_multi(True)

        await self._async_run_group(_join, list(speakers.values()))

    async def async_unjoin_player(self) -> None:
        """Leave the group; without its leader, the whole group ends."""
        speakers = list(self._speakers().values())

        async def _unjoin() -> None:
            if await self.coordinator.async_read_group_role() == GROUP_LEADER:
                # The others would stay in Multi mode and wait for a leader.
                roles = await self._async_read_roles(speakers)
                for speaker, role in roles.items():
                    if role == GROUP_MEMBER:
                        await speaker.async_set_multi(False)
            await self.coordinator.async_set_multi(False)

        await self._async_run_group(_unjoin, speakers)

    async def _async_run_group(
        self,
        command: Callable[[], Awaitable[None]],
        speakers: list[UrbanearsCoordinator],
    ) -> None:
        """Run a group command and refresh every speaker it may have changed."""
        try:
            await self.coordinator.async_run(command)
        finally:
            for speaker in speakers:
                if speaker is not self.coordinator:
                    await speaker.async_request_refresh()

    # Commands

    async def async_turn_on(self) -> None:
        """Switch the speaker on."""
        await self.coordinator.async_run(self.coordinator.async_wake)

    async def async_turn_off(self) -> None:
        """Switch the speaker to standby."""
        await self.coordinator.async_set("sys.power", 0)

    async def async_set_volume_level(self, volume: float) -> None:
        """Set the volume."""
        await self.coordinator.async_set(
            "sys.audio.volume", round(volume * self.coordinator.info.max_volume)
        )

    async def _async_step_volume(self, step: int) -> None:
        """Change the volume by one step, starting at the real volume."""

        async def _step() -> None:
            volume = int(await self.coordinator.api.get("sys.audio.volume") or 0)
            volume = max(0, min(volume + step, self.coordinator.info.max_volume))
            await self.coordinator.api.set("sys.audio.volume", volume)

        await self.coordinator.async_run(_step)

    async def async_volume_up(self) -> None:
        """Turn the volume up."""
        await self._async_step_volume(1)

    async def async_volume_down(self) -> None:
        """Turn the volume down."""
        await self._async_step_volume(-1)

    async def async_mute_volume(self, mute: bool) -> None:
        """Mute the speaker."""

        async def _mute() -> None:
            # The speaker rejects a request that changes nothing.
            if await self.coordinator.api.get("sys.audio.mute") != int(mute):
                await self.coordinator.api.set("sys.audio.mute", int(mute))

        await self.coordinator.async_run(_mute)

    async def _async_control(self, command: int) -> None:
        """Send a playback command."""
        await self.coordinator.async_set("play.control", command)

    async def async_media_play(self) -> None:
        """Start playing."""
        # For a station that is playing, "play" means "stop".
        if self._is_radio and self.state in (
            MediaPlayerState.PLAYING,
            MediaPlayerState.BUFFERING,
        ):
            return
        await self._async_control(CONTROL_PLAY)

    async def async_media_pause(self) -> None:
        """Pause."""
        await self._async_control(CONTROL_PAUSE)

    async def async_media_stop(self) -> None:
        """Stop."""
        await self._async_control(CONTROL_STOP)

    async def async_media_next_track(self) -> None:
        """Skip to the next track."""
        await self._async_control(CONTROL_NEXT)

    async def async_media_previous_track(self) -> None:
        """Go back to the previous track."""
        await self._async_control(CONTROL_PREVIOUS)

    async def async_media_seek(self, position: float) -> None:
        """Jump to a position."""
        await self.coordinator.async_set("play.position", int(position * 1000))

    async def async_set_shuffle(self, shuffle: bool) -> None:
        """Set shuffle."""
        await self.coordinator.async_set("play.shuffle", int(shuffle))

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        """Set repeat."""
        value = next(key for key, mode in REPEAT_MODES.items() if mode == repeat)
        await self.coordinator.async_set("play.repeat", value)

    async def async_select_source(self, source: str) -> None:
        """Select an input."""
        if (mode_id := self._sources.get(source)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_source",
                translation_placeholders={"source": source},
            )
        await self.coordinator.async_run(
            lambda: self.coordinator.async_activate_mode(mode_id)
        )

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        """Select an equalizer preset."""
        for key, label in self.coordinator.info.eq_presets.items():
            if label == sound_mode:
                await self.coordinator.async_set("sys.audio.eqPreset", key)
                return
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_sound_mode",
            translation_placeholders={"sound_mode": sound_mode},
        )

    # Presets

    async def async_play_preset(self, slot: int) -> None:
        """Play a preset, counted from 1."""
        if slot - 1 not in self.coordinator.presets:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="empty_preset",
                translation_placeholders={"slot": str(slot)},
            )
        await self.coordinator.async_play_preset(slot - 1)

    async def async_save_preset(self, slot: int) -> None:
        """Store what is playing, counted from 1."""
        if not self._caps & PlayCaps.ADD_PRESET or self.media_title is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="cannot_save_preset"
            )
        await self.coordinator.async_save_preset(slot - 1)

    async def async_delete_preset(self, slot: int) -> None:
        """Clear a preset, counted from 1."""
        await self.coordinator.async_delete_preset(slot - 1)

    # Media

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Play a preset, a browsed station or the first station found by name."""
        coordinator = self.coordinator
        if media_type == MEDIA_TYPE_STATION:

            async def _play_name() -> None:
                await coordinator.async_activate_mode(MODE_RADIO)
                if await coordinator.api.play_search(media_id) is None:
                    raise FsApiError(f"No station found for {media_id}")

            await coordinator.async_run(_play_name)
            return

        if (slot := parse_preset(media_id)) is not None:
            await self.async_play_preset(slot + 1)
            return

        path = RadioPath.parse(media_id)
        if path is None or not path.keys:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="unsupported_media"
            )

        async def _play() -> None:
            await coordinator.async_activate_mode(MODE_RADIO)
            await coordinator.api.play_item(path.keys, path.term)

        await coordinator.async_run(_play)

    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """Browse presets and internet radio."""
        return await async_browse(self.coordinator, media_content_id)

    async def async_search_media(self, query: SearchMediaQuery) -> SearchMedia:
        """Search radio stations."""
        return SearchMedia(
            result=await async_search(self.coordinator, query.search_query)
        )
