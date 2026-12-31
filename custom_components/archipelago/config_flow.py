"""Config flow: server address, room password and one slot to enter the room."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    DeviceSelector,
    DeviceSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import CannotConnect, ConnectionRefused, async_probe, normalize_address
from .const import (
    CLASS_PROGRESSION,
    CONF_ADDRESS,
    CONF_CLASSES,
    CONF_DEVICES,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_SLOT,
    CONF_SLOTS,
    DOMAIN,
    ITEM_CLASSES,
    SUBENTRY_NOTIFICATION,
)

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

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_NOTIFICATION: NotificationFlow}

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
                # The address may change (server moved): what is kept goes by the entry and by the seed of the game.
                unique_id = data[CONF_ADDRESS].lower()
                if any(
                    other.unique_id == unique_id and other.entry_id != entry.entry_id
                    for other in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")
                followed = entry.options.get(CONF_SLOTS, [])
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    title=data[CONF_ADDRESS],
                    data=data,
                    options={**entry.options, CONF_SLOTS: followed or [data[CONF_SLOT]]},
                )
        return self.async_show_form(
            step_id="reconfigure", data_schema=_schema(user_input or dict(entry.data)), errors=errors
        )


class NotificationFlow(ConfigSubentryFlow):
    """Add or change a notification rule: devices, slots and item classes."""

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        entry = self._get_entry()
        # Only followed slots have a connection, so only they can notify.
        slots = sorted({*entry.options.get(CONF_SLOTS, []), *defaults.get(CONF_SLOTS, [])})
        return vol.Schema(
            {
                vol.Optional(CONF_NAME, description={"suggested_value": defaults.get(CONF_NAME, "")}): str,
                vol.Required(CONF_DEVICES, default=defaults.get(CONF_DEVICES, vol.UNDEFINED)): DeviceSelector(
                    DeviceSelectorConfig(entity=[{"domain": "notify"}], multiple=True)
                ),
                vol.Required(CONF_SLOTS, default=defaults.get(CONF_SLOTS, slots)): SelectSelector(
                    SelectSelectorConfig(options=slots, multiple=True, custom_value=True)
                ),
                vol.Required(CONF_CLASSES, default=defaults.get(CONF_CLASSES, [CLASS_PROGRESSION])): SelectSelector(
                    SelectSelectorConfig(options=ITEM_CLASSES, multiple=True, translation_key="item_class")
                ),
            }
        )

    @staticmethod
    def _check(user_input: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, str]]:
        """Return the title, the data to keep and the form errors."""
        data = {key: list(user_input.get(key) or []) for key in (CONF_DEVICES, CONF_SLOTS, CONF_CLASSES)}
        errors = {key: "required" for key, value in data.items() if not value}
        title = (user_input.get(CONF_NAME) or "").strip() or ", ".join(data[CONF_SLOTS])
        return title, data, errors

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            title, data, errors = self._check(user_input)
            if not errors:
                return self.async_create_entry(title=title, data=data)
        return self.async_show_form(step_id="user", data_schema=self._schema(user_input or {}), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            title, data, errors = self._check(user_input)
            if not errors:
                return self.async_update_and_abort(self._get_entry(), subentry, title=title, data=data)
        defaults = user_input or {**subentry.data, CONF_NAME: subentry.title}
        return self.async_show_form(step_id="reconfigure", data_schema=self._schema(defaults), errors=errors)
