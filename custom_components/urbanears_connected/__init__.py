"""The Urbanears Connected integration."""

from homeassistant.const import CONF_HOST, CONF_PIN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import FsApi
from .const import DOMAIN
from .coordinator import UrbanearsConfigEntry, UrbanearsCoordinator
from .services import async_setup_services
from .setup_discovery import async_setup_discovery

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TEXT,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions and the search for new speakers."""
    async_setup_services(hass)
    async_setup_discovery(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: UrbanearsConfigEntry) -> bool:
    """Set up a speaker."""
    api = FsApi(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PIN]
    )
    coordinator = UrbanearsCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: UrbanearsConfigEntry) -> bool:
    """Unload a speaker."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
