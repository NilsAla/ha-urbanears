"""Media browsing for Urbanears Connected speakers.

Content ids:
  presets                    list of presets
  preset/<slot>              a preset, slot counted from 1
  radio[/<key>...]           folder or station of the internet radio directory
  search/<term>[/<key>...]   the same, starting at the results of a search
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, unquote

from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaType,
)

from .api import FsApiError, NavItem
from .const import DOMAIN, MODE_RADIO, PRESET_SLOTS
from .coordinator import UrbanearsCoordinator

ID_PRESETS = "presets"
ID_PRESET = "preset"
ID_RADIO = "radio"
ID_SEARCH = "search"


@dataclass(frozen=True, slots=True)
class RadioPath:
    """A place in the internet radio directory."""

    keys: list[int]
    term: str | None = None

    @property
    def content_id(self) -> str:
        """Return the content id."""
        root = (
            ID_RADIO
            if self.term is None
            else f"{ID_SEARCH}/{quote(self.term, safe='')}"
        )
        return "/".join([root, *map(str, self.keys)])

    @classmethod
    def parse(cls, content_id: str) -> RadioPath | None:
        """Parse a content id."""
        root, *parts = content_id.split("/")
        term = None
        if root == ID_SEARCH and parts:
            term = unquote(parts.pop(0))
        elif root != ID_RADIO:
            return None
        if not all(part.isdecimal() for part in parts):
            return None
        return cls([int(part) for part in parts], term)


def parse_preset(content_id: str) -> int | None:
    """Return the slot, counted from 0, of a preset content id."""
    root, _, slot = content_id.partition("/")
    if root != ID_PRESET or not slot.isdecimal():
        return None
    return int(slot) - 1 if 1 <= int(slot) <= PRESET_SLOTS else None


def _folder(
    title: str, content_id: str, children: list[BrowseMedia] | None = None, **kwargs
) -> BrowseMedia:
    """Return a folder."""
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_id=content_id,
        media_content_type=MediaType.CHANNELS,
        can_play=False,
        can_expand=True,
        children=children,
        **kwargs,
    )


def _station(title: str, content_id: str, thumbnail: str | None) -> BrowseMedia:
    """Return something to play."""
    return BrowseMedia(
        title=title,
        media_class=MediaClass.CHANNEL,
        media_content_id=content_id,
        media_content_type=MediaType.CHANNEL,
        can_play=True,
        can_expand=False,
        thumbnail=thumbnail,
    )


def _radio_children(items: list[NavItem], parent: RadioPath) -> list[BrowseMedia]:
    """Convert the entries of a radio folder."""
    children = []
    for item in items:
        content_id = RadioPath([*parent.keys, item.key], parent.term).content_id
        if item.is_station:
            children.append(_station(item.name, content_id, item.artwork))
        elif item.is_folder:
            children.append(_folder(item.name, content_id))
    return children


async def _async_prepare_radio(coordinator: UrbanearsCoordinator) -> None:
    """Make sure that the directory can be read without interrupting anything."""
    mode = coordinator.mode
    if coordinator.is_on and mode and mode.id == MODE_RADIO:
        return
    if not coordinator.is_on:
        raise BrowseError(translation_domain=DOMAIN, translation_key="browse_off")
    # The directory only exists while the radio input is active.
    if coordinator.int_value("play.status") in (1, 2, 3, 4):
        raise BrowseError(translation_domain=DOMAIN, translation_key="browse_busy")
    await coordinator.async_activate_mode(MODE_RADIO)
    await coordinator.async_request_refresh()


async def async_browse(
    coordinator: UrbanearsCoordinator, content_id: str | None
) -> BrowseMedia:
    """Browse presets and internet radio."""
    if not content_id:
        return _folder(
            coordinator.config_entry.title,
            "",
            [_folder("Presets", ID_PRESETS), _folder("Internet Radio", ID_RADIO)],
        )
    if content_id == ID_PRESETS:
        return _folder(
            "Presets",
            ID_PRESETS,
            [
                _station(
                    f"{slot + 1}: {preset['name']}",
                    f"{ID_PRESET}/{slot + 1}",
                    preset.get("artworkurl") or None,
                )
                for slot, preset in sorted(coordinator.presets.items())
            ],
        )
    if (path := RadioPath.parse(content_id)) is None:
        raise BrowseError(translation_domain=DOMAIN, translation_key="unknown_media")
    try:
        await _async_prepare_radio(coordinator)
        items, total = await coordinator.api.browse(path.keys, path.term)
    except FsApiError as err:
        raise BrowseError(
            translation_domain=DOMAIN,
            translation_key="rejected",
            translation_placeholders={"error": str(err)},
        ) from err
    return _folder(
        path.term or "Internet Radio",
        content_id,
        _radio_children(items, path),
        not_shown=max(total - len(items), 0),
    )


async def async_search(
    coordinator: UrbanearsCoordinator, term: str
) -> list[BrowseMedia]:
    """Search radio stations."""
    return list(
        (await async_browse(coordinator, RadioPath([], term).content_id)).children or []
    )
