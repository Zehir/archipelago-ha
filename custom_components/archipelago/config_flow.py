"""Config flow: server address, room password and one slot to enter the room."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .client import CannotConnect, ConnectionRefused, async_probe, normalize_address
from .const import CONF_ADDRESS, CONF_PASSWORD, CONF_SLOT, CONF_SLOTS, DOMAIN

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_ADDRESS, default=defaults.get(CONF_ADDRESS, vol.UNDEFINED)): str,
            vol.Optional(CONF_PASSWORD, description={"suggested_value": defaults.get(CONF_PASSWORD, "")}): _PASSWORD,
            vol.Required(CONF_SLOT, default=defaults.get(CONF_SLOT, vol.UNDEFINED)): str,
        }
    )


class ArchipelagoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add or reconfigure an Archipelago room."""

    VERSION = 1

    async def _async_check(self, user_input: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """Try the settings against the server; return them cleaned, and the form errors."""
        data = {
            CONF_ADDRESS: normalize_address(user_input[CONF_ADDRESS]),
            CONF_PASSWORD: user_input.get(CONF_PASSWORD, ""),
            CONF_SLOT: user_input[CONF_SLOT].strip(),
        }
        errors: dict[str, str] = {}
        try:
            await async_probe(
                async_get_clientsession(self.hass), data[CONF_ADDRESS], data[CONF_PASSWORD], data[CONF_SLOT]
            )
        except ConnectionRefused as err:
            if "InvalidPassword" in err.errors:
                errors[CONF_PASSWORD] = "invalid_password"
            if "InvalidSlot" in err.errors:
                errors[CONF_SLOT] = "invalid_slot"
            if not errors:
                errors["base"] = "refused"
        except CannotConnect:
            errors["base"] = "cannot_connect"
        return data, errors

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_check(user_input)
            if not errors:
                await self.async_set_unique_id(data[CONF_ADDRESS].lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=data[CONF_ADDRESS], data=data, options={CONF_SLOTS: [data[CONF_SLOT]]}
                )
        return self.async_show_form(step_id="user", data_schema=_schema(user_input or {}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Another game on the same server, a new address or a new password."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_check(user_input)
            if not errors:
                await self.async_set_unique_id(data[CONF_ADDRESS].lower())
                self._abort_if_unique_id_mismatch(reason="another_room")
                followed = entry.options.get(CONF_SLOTS, [])
                return self.async_update_reload_and_abort(
                    entry,
                    title=data[CONF_ADDRESS],
                    data=data,
                    options={**entry.options, CONF_SLOTS: followed or [data[CONF_SLOT]]},
                )
        return self.async_show_form(
            step_id="reconfigure", data_schema=_schema(user_input or dict(entry.data)), errors=errors
        )
