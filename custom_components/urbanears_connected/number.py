"""Bass and treble of Urbanears Connected speakers."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EqBand, UrbanearsConfigEntry, UrbanearsCoordinator
from .entity import UrbanearsEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UrbanearsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the equalizer bands."""
    coordinator = entry.runtime_data
    async_add_entities(EqLevel(coordinator, band) for band in coordinator.info.eq_bands)


class EqLevel(UrbanearsEntity, NumberEntity):
    """A band of the equalizer."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1

    def __init__(self, coordinator: UrbanearsCoordinator, band: EqBand) -> None:
        """Initialize the band."""
        super().__init__(coordinator, band.label.lower())
        self._band = band
        self._attr_native_min_value = band.minimum
        self._attr_native_max_value = band.maximum

    @property
    def native_value(self) -> int | None:
        """Return the level."""
        return self.coordinator.int_value(self._band.node)

    async def async_set_native_value(self, value: float) -> None:
        """Set the level."""
        await self.coordinator.async_set_eq_level(self._band, round(value))
