"""Buttons of Urbanears Connected speakers."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MODE_BLUETOOTH
from .coordinator import UrbanearsConfigEntry
from .entity import UrbanearsEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: UrbanearsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    async_add_entities(
        [BluetoothPairingButton(entry.runtime_data, "bluetooth_pairing")]
    )


class BluetoothPairingButton(UrbanearsEntity, ButtonEntity):
    """Make the speaker visible for new Bluetooth devices."""

    async def async_press(self) -> None:
        """Switch to Bluetooth and start pairing."""

        async def _pair() -> None:
            await self.coordinator.async_activate_mode(MODE_BLUETOOTH)
            await self.coordinator.api.set("bluetooth.discoverableState", 1)

        await self.coordinator.async_run(_pair)
