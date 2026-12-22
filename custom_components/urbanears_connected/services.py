"""Actions of the Urbanears Connected integration."""

import probatio

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import service

from .const import DOMAIN, PRESET_SLOTS

ATTR_SLOT = "slot"
SLOT_SCHEMA = {
    probatio.Required(ATTR_SLOT): probatio.All(
        probatio.Coerce(int), probatio.Range(min=1, max=PRESET_SLOTS)
    )
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the preset actions."""
    for name in ("play_preset", "save_preset", "delete_preset"):
        service.async_register_platform_entity_service(
            hass,
            DOMAIN,
            name,
            entity_domain=MEDIA_PLAYER_DOMAIN,
            func=f"async_{name}",
            schema=SLOT_SCHEMA,
        )
