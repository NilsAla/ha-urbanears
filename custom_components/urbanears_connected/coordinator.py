"""Data update coordinator for Urbanears Connected speakers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import FsApi, FsApiAuthError, FsApiConnectionError, FsApiError, Value
from .const import (
    DOMAIN,
    GROUP_LEADER,
    GROUP_SOLO,
    MODE_STANDBY,
    PRESET_REFRESH_INTERVAL,
    PRESET_SLOTS,
    SCAN_INTERVAL,
    SOURCE_NAMES,
)

_LOGGER = logging.getLogger(__name__)

POLLED_NODES = (
    "sys.power",
    "sys.mode",
    "sys.audio.volume",
    "sys.audio.mute",
    "sys.audio.eqPreset",
    "sys.audio.eqCustom.param0",
    "sys.audio.eqCustom.param1",
    "play.status",
    "play.caps",
    "play.position",
    "play.shuffle",
    "play.repeat",
    "play.info.name",
    "play.info.text",
    "play.info.artist",
    "play.info.album",
    "play.info.graphicUri",
    "play.info.duration",
    "nav.preset.currentPreset",
    "bluetooth.discoverableState",
    "multiroom.device.transportOptimisation",
    "multiroom.group.state",
    "multiroom.group.id",
    "sys.info.friendlyName",
)

type UrbanearsConfigEntry = ConfigEntry[UrbanearsCoordinator]


@dataclass(frozen=True, slots=True)
class Mode:
    """An input of the speaker."""

    key: int
    id: str
    selectable: bool

    @property
    def name(self) -> str:
        """Return the name to display."""
        return SOURCE_NAMES.get(self.id, self.id)


@dataclass(frozen=True, slots=True)
class EqBand:
    """A band of the custom equalizer."""

    index: int
    label: str
    minimum: int
    maximum: int

    @property
    def node(self) -> str:
        """Return the node that holds the level."""
        return f"sys.audio.eqCustom.param{self.index}"


@dataclass(slots=True)
class SpeakerInfo:
    """What does not change while the integration is loaded."""

    mac: str
    model: str
    firmware: str | None
    serial: str | None
    max_volume: int
    modes: dict[int, Mode] = field(default_factory=dict)
    eq_presets: dict[int, str] = field(default_factory=dict)
    eq_bands: list[EqBand] = field(default_factory=list)


class UrbanearsCoordinator(DataUpdateCoordinator[dict[str, Value]]):
    """Poll one speaker and send commands to it."""

    config_entry: UrbanearsConfigEntry
    info: SpeakerInfo

    def __init__(
        self, hass: HomeAssistant, entry: UrbanearsConfigEntry, api: FsApi
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=SCAN_INTERVAL,
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=0.5, immediate=False
            ),
        )
        self.api = api
        self.presets: dict[int, dict[str, Any]] = {}
        self._presets_read_at: float | None = None

    async def _async_setup(self) -> None:
        """Read the capabilities of the speaker."""
        api = self.api
        try:
            values = await api.get_many(
                (
                    "sys.info.radioId",
                    "sys.info.modelName",
                    "sys.info.version",
                    "sys.info.serialNumber",
                    "sys.caps.volumeSteps",
                )
            )
            modes = await api.get_list("sys.caps.validModes")
            eq_presets = await api.get_list("sys.caps.eqPresets")
            eq_bands = await api.get_list("sys.caps.eqBands")
        except FsApiAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FsApiError as err:
            raise UpdateFailed(str(err)) from err
        firmware = str(values["sys.info.version"] or "") or None
        self.info = SpeakerInfo(
            mac=str(values["sys.info.radioId"] or ""),
            model=str(values["sys.info.modelName"] or "Connected Speaker"),
            firmware=firmware.rpartition("_")[2] if firmware else None,
            serial=str(values["sys.info.serialNumber"] or "") or None,
            # The number of steps includes zero.
            max_volume=max(int(values["sys.caps.volumeSteps"] or 33) - 1, 1),
            modes={
                mode["key"]: Mode(mode["key"], mode["id"], bool(mode["selectable"]))
                for mode in modes
            },
            eq_presets={preset["key"]: preset["label"] for preset in eq_presets},
            eq_bands=[
                EqBand(band["key"], band["label"], band["min"], band["max"])
                for band in eq_bands
            ],
        )

    async def _async_update_data(self) -> dict[str, Value]:
        """Poll the speaker."""
        try:
            data = await self.api.get_many(POLLED_NODES)
            if (
                self._presets_read_at is None
                or time.monotonic() - self._presets_read_at > PRESET_REFRESH_INTERVAL
            ):
                await self._async_read_presets()
        except FsApiAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FsApiError as err:
            raise UpdateFailed(str(err)) from err
        return data

    async def _async_read_presets(self) -> None:
        """Read the presets; not being able to is no reason to be unavailable."""
        try:
            self.presets = await self.api.get_presets(PRESET_SLOTS)
        except FsApiConnectionError:
            raise
        except FsApiError as err:
            _LOGGER.debug("Cannot read the presets: %s", err)
        self._presets_read_at = time.monotonic()

    # State helpers

    def int_value(self, node: str) -> int | None:
        """Return a numeric value."""
        value = self.data.get(node)
        return value if isinstance(value, int) else None

    def text_value(self, node: str) -> str | None:
        """Return a text, or None when it is empty."""
        value = self.data.get(node)
        return value if isinstance(value, str) and value else None

    @property
    def is_on(self) -> bool:
        """Return if the speaker is switched on."""
        return self.int_value("sys.power") == 1

    @property
    def mode(self) -> Mode | None:
        """Return the active input."""
        key = self.int_value("sys.mode")
        return None if key is None else self.info.modes.get(key)

    @property
    def group_role(self) -> int:
        """Return the role in the Multi group."""
        return self.int_value("multiroom.group.state") or GROUP_SOLO

    @property
    def group_id(self) -> str | None:
        """Return the id of the Multi group, or None in Solo mode."""
        if self.group_role == GROUP_SOLO:
            return None
        return self.text_value("multiroom.group.id")

    # Commands

    async def async_run(self, command: Callable[[], Awaitable[Any]]) -> Any:
        """Run a command, translate its errors and refresh the state."""
        try:
            return await command()
        except FsApiConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_reach",
            ) from err
        except FsApiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="rejected",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            await self.async_request_refresh()

    async def async_set(self, node: str, value: int | str) -> None:
        """Write one node."""
        await self.async_run(lambda: self.api.set(node, value))

    async def async_wake(self) -> None:
        """Switch the speaker on and wait until it accepts an input."""
        if await self.api.get("sys.power") == 1:
            return
        await self.api.set("sys.power", 1)
        for _ in range(20):
            await asyncio.sleep(0.25)
            values = await self.api.get_many(("sys.power", "sys.mode"))
            mode = self.info.modes.get(values["sys.mode"])  # type: ignore[arg-type]
            if values["sys.power"] == 1 and mode and mode.id != MODE_STANDBY:
                return

    async def async_activate_mode(self, mode_id: str) -> None:
        """Switch to an input, waking the speaker if needed."""
        mode = next((m for m in self.info.modes.values() if m.id == mode_id), None)
        if mode is None:
            raise FsApiError(f"This speaker has no input {mode_id}")
        await self.async_wake()
        if await self.api.get("sys.mode") == mode.key:
            return
        await self.api.set("sys.mode", mode.key)
        for _ in range(20):
            if await self.api.get("sys.mode") == mode.key:
                return
            await asyncio.sleep(0.25)

    async def async_read_group_role(self) -> int:
        """Read the current role in the Multi group."""
        return int(await self.api.get("multiroom.group.state") or GROUP_SOLO)

    async def async_set_multi(self, multi: bool) -> None:
        """Switch between Solo and Multi, like a push on the VOLUME knob.

        There is one Multi group per network. The first speaker in it leads, and
        the others play what the leader plays.
        """
        # The speaker rejects a request that changes nothing.
        if (await self.async_read_group_role() != GROUP_SOLO) == multi:
            return
        if multi:
            await self.async_wake()
        await self.api.set("multiroom.singlegroup.state", int(multi))
        await self._async_wait_for_group_role(
            lambda role: (role != GROUP_SOLO) == multi
        )

    async def async_lead_group(self) -> None:
        """Switch to Multi as the leader."""
        # A speaker that still knows another leader joins as a member, which
        # changes its input and stops what it plays. Give it time to notice that
        # the leader has left.
        for _ in range(8):
            others = await self.api.get_list("multiroom.device.listAll")
            if all(other.get("grouprole") != GROUP_LEADER for other in others):
                break
            await asyncio.sleep(0.25)
        await self.async_set_multi(True)
        if await self.async_read_group_role() != GROUP_LEADER:
            await self.api.set("multiroom.group.state", GROUP_LEADER)
            await self._async_wait_for_group_role(lambda role: role == GROUP_LEADER)

    async def _async_wait_for_group_role(self, reached: Callable[[int], bool]) -> None:
        """Wait until the speaker has changed its role in the group."""
        for _ in range(20):
            if reached(await self.async_read_group_role()):
                return
            await asyncio.sleep(0.25)
        raise FsApiError("The speaker did not change its role in the group")

    async def async_play_preset(self, slot: int) -> None:
        """Play a preset, counted from 0."""

        async def _play() -> None:
            await self.async_wake()
            await self.api.select_preset(slot)

        await self.async_run(_play)

    async def async_save_preset(self, slot: int) -> None:
        """Store what is playing in a preset slot, counted from 0."""

        async def _save() -> None:
            await self.api.set("play.addPreset", slot)
            await asyncio.sleep(1)
            status = await self.api.get("play.addPresetStatus")
            await self._async_read_presets()
            if status or slot not in self.presets:
                raise FsApiError("The speaker did not store the preset")

        await self.async_run(_save)

    async def async_delete_preset(self, slot: int) -> None:
        """Clear a preset slot, counted from 0."""

        async def _delete() -> None:
            await self.api.delete_preset(slot)
            await self._async_read_presets()

        await self.async_run(_delete)

    async def async_set_eq_level(self, band: EqBand, level: int) -> None:
        """Set one band of the custom equalizer.

        Factory presets also show up in the band values, so switch to the custom
        preset first and write all bands to keep the ones that were not changed.
        """

        async def _set() -> None:
            levels = await self.api.get_many(b.node for b in self.info.eq_bands)
            levels[band.node] = level
            await self.api.set("sys.audio.eqPreset", 0)
            for node, value in levels.items():
                if value is not None:
                    await self.api.set(node, value)

        await self.async_run(_set)
