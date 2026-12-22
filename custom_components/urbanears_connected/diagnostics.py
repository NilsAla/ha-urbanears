"""Diagnostics of the Urbanears Connected integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import UrbanearsConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: UrbanearsConfigEntry
) -> dict[str, Any]:
    """Return what helps to understand a problem."""
    coordinator = entry.runtime_data
    return {
        "info": async_redact_data(asdict(coordinator.info), {"mac", "serial"}),
        "state": coordinator.data,
        "preset_slots": sorted(slot + 1 for slot in coordinator.presets),
    }
