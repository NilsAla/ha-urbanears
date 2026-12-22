"""Switches of Urbanears Connected speakers."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import UrbanearsConfigEntry
from .entity import UrbanearsEntity

PARALLEL_UPDATES = 1
NODE = "multiroom.device.transportOptimisation"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UrbanearsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    async_add_entities(
        [TransportOptimisationSwitch(entry.runtime_data, "transport_optimisation")]
    )


class TransportOptimisationSwitch(UrbanearsEntity, SwitchEntity):
    """Prefer a stable multiroom stream over its quality."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        """Return if the stream is optimised."""
        value = self.coordinator.int_value(NODE)
        return None if value is None else value == 1

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Optimise the stream."""
        await self.coordinator.async_set(NODE, 1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Do not optimise the stream."""
        await self.coordinator.async_set(NODE, 0)
