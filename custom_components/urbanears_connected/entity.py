"""Base entity for Urbanears Connected speakers."""

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import UrbanearsCoordinator


class UrbanearsEntity(CoordinatorEntity[UrbanearsCoordinator]):
    """An entity of the speaker."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: UrbanearsCoordinator, key: str | None) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        info = coordinator.info
        mac = format_mac(info.mac)
        self._attr_unique_id = f"{mac}_{key}" if key else mac
        if key:
            self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac)},
            manufacturer="Urbanears",
            model=info.model,
            name=coordinator.config_entry.title,
            serial_number=info.serial,
            sw_version=info.firmware,
        )
