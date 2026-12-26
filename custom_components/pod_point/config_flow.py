"""Adds config flow for Pod Point."""

import logging
from collections.abc import Mapping
from typing import Any

from homeassistant import config_entries
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from podpointclient.client import PodPointClient
from podpointclient.errors import (
    APIError,
    AuthError,
    MfaError,
    MfaRequired,
    SessionError,
)
import voluptuous as vol

from .const import (
    CONF_EMAIL,
    CONF_HTTP_DEBUG,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    DEFAULT_HTTP_DEBUG,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import PodPointConfigEntry

_LOGGER = logging.getLogger(__name__)


class PodPointFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for Pod Point."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._errors: dict[str, str] = {}

    # pylint: disable=unused-argument
    async def async_step_reauth(
        self, user_input: Mapping[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Perform reauth upon an API authentication error."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Dialog that informs the user that reauth is required."""
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=vol.Schema({}),
            )
        return await self.async_step_user()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Let the user update the credentials of an existing entry."""
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle a flow initialized by the user."""
        self._errors = {}

        if user_input is None:
            email = ""
            if entry := self._existing_entry():
                email = entry.data[CONF_EMAIL]
            return await self._show_config_form(email)

        email = user_input[CONF_EMAIL].strip()
        entry = self._existing_entry()
        if entry and email.lower() != entry.data[CONF_EMAIL].strip().lower():
            return self.async_abort(reason="wrong_account")

        client = PodPointClient(
            username=email,
            password=user_input[CONF_PASSWORD],
            session=async_get_clientsession(self.hass),
        )
        try:
            valid = await client.async_credentials_verified()
        except (MfaRequired, MfaError):
            # Pod Point block third parties from requesting
            # the SMS code, so two-step verification cannot be completed.
            self._errors["base"] = "mfa_unsupported"
            return await self._show_config_form(email)
        except AuthError:
            self._errors["base"] = "auth"
            return await self._show_config_form(email)
        except SessionError:
            self._errors["base"] = "session"
            return await self._show_config_form(email)
        except APIError as exception:
            # Only the type and status: the message can hold a response body
            _LOGGER.warning(
                "Could not connect to Pod Point: %s (HTTP status %s)",
                type(exception).__name__,
                exception.status,
            )
            self._errors["base"] = "cannot_connect"
            return await self._show_config_form(email)
        except Exception as exception:  # pylint: disable=broad-except
            # Only the type: the message can hold a response body
            _LOGGER.error("Unexpected error signing in: %s", type(exception).__name__)
            self._errors["base"] = "unknown"
            return await self._show_config_form(email)

        # The credentials work, but there is nothing to set up
        if not valid:
            self._errors["base"] = "no_pods"
            return await self._show_config_form(email)

        return await self._async_finish_login(client)

    async def _async_finish_login(
        self, client: PodPointClient
    ) -> config_entries.ConfigFlowResult:
        data = {CONF_EMAIL: client.email, CONF_PASSWORD: client.password}
        if (
            isinstance(refresh_token := client.auth.refresh_token, str)
            and refresh_token
        ):
            data[CONF_REFRESH_TOKEN] = refresh_token
        if entry := self._existing_entry():
            # Reload explicitly: the entry's update listener only reloads on
            # options changes, so that saving a refresh token does not reload.
            self.hass.config_entries.async_update_entry(entry, data=data)
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason=f"{self.source}_successful")
        await self.async_set_unique_id(client.email.lower())
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=client.email, data=data)

    def _existing_entry(self) -> PodPointConfigEntry | None:
        """The entry being reauthenticated or reconfigured, if any."""
        if self.source == config_entries.SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == config_entries.SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: PodPointConfigEntry,
    ) -> "PodPointOptionsFlowHandler":
        return PodPointOptionsFlowHandler(config_entry)

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> config_entries.ConfigFlowResult:
        formatted_mac = format_mac(discovery_info.macaddress)
        _LOGGER.debug("Found PodPoint device via DHCP")

        await self.async_set_unique_id(formatted_mac)
        self._abort_if_unique_id_configured()

        if self._async_current_entries(include_ignore=False):
            return self.async_abort(reason="already_configured")

        return await self.async_step_user()

    async def _show_config_form(self, email: str) -> config_entries.ConfigFlowResult:
        """Show the login form."""
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_EMAIL, default=email): str,
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=self._errors,
        )


class PodPointOptionsFlowHandler(config_entries.OptionsFlow):
    """Pod Point config flow options handler."""

    def __init__(self, config_entry: PodPointConfigEntry) -> None:
        """Initialize HACS options flow."""
        # `config_entry` is a read-only property on OptionsFlow as of Home Assistant
        # 2024.11, and is populated by the flow manager. Assigning it raises
        # AttributeError, which the frontend shows as
        # "Config flow could not be loaded: 500 Internal Server Error".
        self.options = dict(config_entry.options)

    async def async_step_init(
        self, _: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:  # pylint: disable=unused-argument
        """Manage the options."""
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle a flow initialized by the user."""
        if user_input is not None:
            self.options.update(user_input)
            return await self._update_options()

        platforms_schema = {
            vol.Required(
                x,
                default=self.options.get(x, True),
            ): bool
            for x in sorted(PLATFORMS)
        }

        debug_schema = {
            vol.Required(
                CONF_HTTP_DEBUG,
                default=self.options.get(CONF_HTTP_DEBUG, DEFAULT_HTTP_DEBUG),
            ): bool
        }

        options_schema = vol.Schema({**platforms_schema, **debug_schema})

        return self.async_show_form(step_id="user", data_schema=options_schema)

    async def _update_options(self) -> config_entries.ConfigFlowResult:
        """Update config entry options."""
        return self.async_create_entry(
            title=self.config_entry.data.get(CONF_EMAIL, ""), data=self.options
        )
