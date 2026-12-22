"""Config flow of the Urbanears Connected integration."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Mapping
import logging
from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PIN
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.typing import DiscoveryInfoType

from .api import FsApi, FsApiAuthError, FsApiConnectionError, FsApiError
from .const import CONF_SSID, DEFAULT_PIN, DOMAIN
from .provisioning import (
    HomeNetwork,
    NewSpeaker,
    ProvisioningError,
    SetupWifi,
    SpeakerSetup,
    async_find_speaker,
)

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Required(CONF_PIN, default=DEFAULT_PIN): str,
    }
)
PIN_SCHEMA = probatio.Schema({probatio.Required(CONF_PIN): str})


class UrbanearsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a speaker."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._host = ""
        self._name = ""
        # Setup of a new speaker
        self._wifi: SetupWifi | None = None
        self._task: asyncio.Task[Any] | None = None
        self._ssids: list[str] = []
        self._ssid = ""
        self._setup: SpeakerSetup | None = None
        self._speaker: NewSpeaker | None = None
        self._networks: list[HomeNetwork] = []
        self._current_ssid: str | None = None
        self._input: dict[str, Any] = {}
        self._applied = False
        self._error: str | None = None

    async def _async_identify(self, host: str, pin: str) -> dict[str, str]:
        """Read name and id of the speaker, return errors for the form."""
        api = FsApi(async_get_clientsession(self.hass), host, pin)
        try:
            values = await api.get_many(("sys.info.radioId", "sys.info.friendlyName"))
        except FsApiAuthError:
            return {"base": "invalid_auth"}
        except FsApiConnectionError:
            return {"base": "cannot_connect"}
        except FsApiError:
            return {"base": "not_supported"}
        except ValueError:
            return {CONF_HOST: "invalid_host"}
        if not values["sys.info.radioId"]:
            return {"base": "not_supported"}
        self._host = host
        self._name = str(values["sys.info.friendlyName"] or "Urbanears")
        await self.async_set_unique_id(
            format_mac(str(values["sys.info.radioId"])), raise_on_progress=False
        )
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose between a speaker in the network and a new one."""
        if not is_hassio(self.hass):
            return await self.async_step_address()
        return self.async_show_menu(step_id="user", menu_options=["setup", "address"])

    async def async_step_address(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            pin = user_input[CONF_PIN].strip()
            if not (errors := await self._async_identify(host, pin)):
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self.async_create_entry(
                    title=self._name, data={CONF_HOST: host, CONF_PIN: pin}
                )
        return self.async_show_form(
            step_id="address",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a speaker that was found in the network."""
        host = discovery_info.host
        self._async_abort_entries_match({CONF_HOST: host})
        if errors := await self._async_identify(host, DEFAULT_PIN):
            return self.async_abort(reason=next(iter(errors.values())))
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Follow a configured speaker to its new address."""
        await self.async_set_unique_id(format_mac(discovery_info.macaddress))
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        return self.async_abort(reason="not_supported")

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a speaker that was found."""
        if user_input is not None:
            return self.async_create_entry(
                title=self._name, data={CONF_HOST: self._host, CONF_PIN: DEFAULT_PIN}
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": self._name}
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change address or PIN."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            pin = user_input[CONF_PIN].strip()
            if not (errors := await self._async_identify(host, pin)):
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_PIN: pin}
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a PIN that is no longer accepted."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new PIN."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            pin = user_input[CONF_PIN].strip()
            if not (errors := await self._async_identify(entry.data[CONF_HOST], pin)):
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PIN: pin}
                )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=PIN_SCHEMA, errors=errors
        )

    # Setup of a new speaker through its own Wi-Fi

    @property
    def _setup_wifi(self) -> SetupWifi:
        """Return the Wi-Fi adapter of the server."""
        if self._wifi is None:
            self._wifi = SetupWifi(self.hass)
        return self._wifi

    @callback
    def async_remove(self) -> None:
        """Give the Wi-Fi adapter back when the dialog ends in any way."""
        if self._task and not self._task.done():
            self._task.cancel()
        if self._wifi:
            self._wifi.release_soon()

    @callback
    def _start(self, target: Coroutine[Any, Any, Any]) -> None:
        """Start a task for a progress step.

        It must not finish at once: Home Assistant would hand the input of the
        previous step to the next one.
        """
        self._task = self.hass.async_create_task(target, eager_start=False)

    @callback
    def _take_result(self) -> Any:
        """Return the result of the finished task, remember its error."""
        task, self._task, self._error = self._task, None, None
        assert task is not None
        try:
            return task.result()
        except ProvisioningError as err:
            self._error = str(err)
            return None

    async def async_step_integration_discovery(
        self, discovery_info: DiscoveryInfoType
    ) -> ConfigFlowResult:
        """Handle the setup Wi-Fi of a new speaker."""
        self._ssid = discovery_info[CONF_SSID]
        await self.async_set_unique_id(self._ssid)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": self._ssid.replace("_", " ")}
        return await self.async_step_setup_confirm()

    async def async_step_setup_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before joining the setup Wi-Fi."""
        if user_input is not None:
            return await self.async_step_setup_connect()
        self._set_confirm_only()
        return self.async_show_form(
            step_id="setup_confirm", description_placeholders={"ssid": self._ssid}
        )

    async def async_step_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Search for speakers in setup mode."""
        if self._task is None:
            self._start(self._setup_wifi.scan())
        if not self._task.done():
            return self.async_show_progress(
                step_id="setup",
                progress_action="searching",
                progress_task=self._task,
            )
        self._ssids = self._take_result() or []
        if self._error:
            return self.async_show_progress_done(next_step_id="setup_failed")
        return self.async_show_progress_done(
            next_step_id="setup_pick" if self._ssids else "setup_none"
        )

    async def async_step_setup_none(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain how to get a speaker into setup mode."""
        return self.async_show_menu(
            step_id="setup_none", menu_options=["setup", "address"]
        )

    async def async_step_setup_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """End the setup with the reason."""
        return self.async_abort(reason=self._error or "cannot_join")

    async def async_step_setup_pick(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one of the speakers that were found."""
        if user_input is not None:
            self._ssid = user_input[CONF_SSID]
            await self.async_set_unique_id(self._ssid, raise_on_progress=False)
            return await self.async_step_setup_connect()
        return self.async_show_form(
            step_id="setup_pick",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_SSID, default=self._ssids[0]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=self._ssids, mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
        )

    async def _async_join(self) -> None:
        """Join the setup Wi-Fi and read the speaker."""
        try:
            host = await self._setup_wifi.connect(self._ssid)
            self._setup = SpeakerSetup(self.hass, host)
            self._speaker = await self._setup.identify()
            self._networks = await self._setup.networks()
        except ProvisioningError:
            await self._setup_wifi.release()
            raise
        self._current_ssid = await self._async_ssid_of_other_speaker()

    async def _async_ssid_of_other_speaker(self) -> str | None:
        """Suggest the network that a configured speaker already uses."""
        for entry in self.hass.config_entries.async_loaded_entries(DOMAIN):
            try:
                value = await entry.runtime_data.api.get("sys.net.wlan.connectedSSID")
                return bytes.fromhex(str(value)).rstrip(b"\0").decode()
            except (FsApiError, ValueError):
                continue
        return None

    async def async_step_setup_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Join the setup Wi-Fi."""
        if self._task is None:
            self._start(self._async_join())
        if not self._task.done():
            return self.async_show_progress(
                step_id="setup_connect",
                progress_action="connecting",
                description_placeholders={"ssid": self._ssid},
                progress_task=self._task,
            )
        self._take_result()
        if not self._error and not self._networks:
            self._error = "no_networks"
        return self.async_show_progress_done(
            next_step_id="setup_failed" if self._error else "setup_wifi"
        )

    async def async_step_setup_wifi(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the home network."""
        assert self._speaker is not None
        errors: dict[str, str] = {}
        if self._error:
            errors["base"], self._error = self._error, None
        if user_input is not None:
            secured = {n.ssid: n.secured for n in self._networks}
            length = len(user_input.get(CONF_PASSWORD, "").encode())
            if secured.get(user_input[CONF_SSID], True) and not 8 <= length <= 64:
                errors[CONF_PASSWORD] = "password_length"
            elif not user_input[CONF_NAME].strip():
                errors[CONF_NAME] = "name_required"
            else:
                self._input = user_input
                self._applied = False
                return await self.async_step_setup_apply()
        ssids = [n.ssid for n in self._networks]
        suggested = user_input or {
            CONF_SSID: self._current_ssid if self._current_ssid in ssids else ssids[0],
            CONF_NAME: self._speaker.name,
            # Keep everything but the password after an error.
            **{k: v for k, v in self._input.items() if k != CONF_PASSWORD},
        }
        return self.async_show_form(
            step_id="setup_wifi",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required(CONF_SSID): SelectSelector(
                            SelectSelectorConfig(
                                options=ssids, mode=SelectSelectorMode.DROPDOWN
                            )
                        ),
                        probatio.Optional(CONF_PASSWORD): TextSelector(
                            TextSelectorConfig(
                                type=TextSelectorType.PASSWORD,
                                autocomplete="off",
                            )
                        ),
                        probatio.Required(CONF_NAME): str,
                    }
                ),
                suggested,
            ),
            description_placeholders={"model": self._speaker.model},
            errors=errors,
        )

    async def _async_apply(self) -> str:
        """Send the settings and wait for the speaker in the home network."""
        assert self._speaker is not None
        name = self._input[CONF_NAME].strip()
        if not self._applied:
            if not self._setup_wifi.connected:
                # The dialog was open for so long that the adapter was given back.
                await self._async_join()
            assert self._setup is not None
            await self._setup.apply(
                self._input[CONF_SSID], self._input.get(CONF_PASSWORD, ""), name
            )
            self._applied = True
            self._input.pop(CONF_PASSWORD, None)
            await self._setup_wifi.release()
        return await async_find_speaker(self.hass, self._speaker, name)

    async def async_step_setup_apply(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect the speaker to the home network."""
        if self._task is None:
            self._start(self._async_apply())
        if not self._task.done():
            return self.async_show_progress(
                step_id="setup_apply",
                progress_action="applying",
                description_placeholders={"network": self._input[CONF_SSID]},
                progress_task=self._task,
            )
        self._host = self._take_result() or ""
        if not self._error:
            return self.async_show_progress_done(next_step_id="setup_finish")
        if self._applied:
            return self.async_show_progress_done(next_step_id="setup_not_found")
        return self.async_show_progress_done(
            next_step_id="setup_wifi" if self._setup_wifi.connected else "setup_failed"
        )

    async def async_step_setup_not_found(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The speaker did not show up: wait longer or enter the data again."""
        return self.async_show_menu(
            step_id="setup_not_found",
            menu_options=["setup_apply", "setup_connect"],
            description_placeholders={"network": self._input[CONF_SSID]},
        )

    async def async_step_setup_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add the speaker."""
        assert self._speaker is not None
        await self.async_set_unique_id(self._speaker.mac, raise_on_progress=False)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})
        return self.async_create_entry(
            title=self._input[CONF_NAME].strip(),
            data={CONF_HOST: self._host, CONF_PIN: DEFAULT_PIN},
        )
