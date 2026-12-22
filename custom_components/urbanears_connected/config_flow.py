"""Config flow of the Urbanears Connected integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PIN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import FsApi, FsApiAuthError, FsApiConnectionError, FsApiError
from .const import DEFAULT_PIN, DOMAIN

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
            step_id="user",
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
