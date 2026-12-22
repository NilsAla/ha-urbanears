"""Name of Urbanears Connected speakers."""

from homeassistant.components.text import TextEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import UrbanearsConfigEntry
from .entity import UrbanearsEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UrbanearsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the speaker name."""
    async_add_entities([SpeakerName(entry.runtime_data, "speaker_name")])


class SpeakerName(UrbanearsEntity, TextEntity):
    """The name other apps show for the speaker."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min = 1
    _attr_native_max = 32

    @property
    def native_value(self) -> str | None:
        """Return the name."""
        return self.coordinator.text_value("sys.info.friendlyName")

    async def async_set_value(self, value: str) -> None:
        """Rename the speaker."""
        await self.coordinator.async_set("sys.info.friendlyName", value.strip())
