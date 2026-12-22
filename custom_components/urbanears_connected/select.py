"""Preset selection of Urbanears Connected speakers."""

from homeassistant.components.select import SelectEntity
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
    """Set up the preset selection."""
    async_add_entities([PresetSelect(entry.runtime_data, "preset")])


class PresetSelect(UrbanearsEntity, SelectEntity):
    """Play one of the stored presets."""

    @property
    def _names(self) -> dict[int, str]:
        """Return the label of each used slot."""
        return {
            slot: f"{slot + 1}: {preset['name']}"
            for slot, preset in self.coordinator.presets.items()
        }

    @property
    def options(self) -> list[str]:
        """Return the used slots."""
        return list(self._names.values())

    @property
    def current_option(self) -> str | None:
        """Return the preset that is active."""
        slot = self.coordinator.int_value("nav.preset.currentPreset")
        if not self.coordinator.is_on or slot is None:
            return None
        return self._names.get(slot)

    async def async_select_option(self, option: str) -> None:
        """Play a preset."""
        slot = next(slot for slot, name in self._names.items() if name == option)
        await self.coordinator.async_play_preset(slot)
