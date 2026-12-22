"""Look for new speakers that wait for their setup."""

from datetime import datetime, timedelta

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import UnknownFlow
from homeassistant.helpers import discovery_flow
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.start import async_at_started

from .const import CONF_SSID, DOMAIN
from .provisioning import ProvisioningError, SetupWifi

SCAN_INTERVAL = timedelta(minutes=5)

# A single scan can miss a network that is still there.
MISSES_UNTIL_GONE = 2


@callback
def async_setup_discovery(hass: HomeAssistant) -> None:
    """Scan for setup Wi-Fis with the idle adapter of the server."""
    if not is_hassio(hass):
        return
    wifi = SetupWifi(hass)
    misses: dict[str, int] = {}

    async def scan(_now: datetime | None = None) -> None:
        try:
            visible = await wifi.scan()
        except ProvisioningError:
            return
        for ssid in visible:
            misses.pop(ssid, None)
            discovery_flow.async_create_flow(
                hass,
                DOMAIN,
                context={"source": SOURCE_INTEGRATION_DISCOVERY},
                data={CONF_SSID: ssid},
            )
        for flow in hass.config_entries.flow.async_progress_by_handler(
            DOMAIN, match_context={"source": SOURCE_INTEGRATION_DISCOVERY}
        ):
            ssid = flow["context"].get("unique_id") or ""
            if ssid in visible or flow.get("step_id") != "setup_confirm":
                continue
            misses[ssid] = misses.get(ssid, 0) + 1
            if misses[ssid] >= MISSES_UNTIL_GONE:
                del misses[ssid]
                try:
                    hass.config_entries.flow.async_abort(flow["flow_id"])
                except UnknownFlow:
                    pass

    async def started(hass: HomeAssistant) -> None:
        async_track_time_interval(
            hass, scan, SCAN_INTERVAL, cancel_on_shutdown=True, name="New speakers"
        )
        hass.async_create_background_task(scan(), "Look for new speakers")

    async_at_started(hass, started)
