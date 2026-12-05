"""Services for the Pod Point integration."""

from datetime import datetime, timezone
import logging
from typing import List

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import homeassistant.helpers.config_validation as cv
from podpointclient.client import PodPointClient
from podpointclient.pod import Pod
import voluptuous as vol

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_HOURS,
    ATTR_MINUTES,
    ATTR_SECONDS,
    DOMAIN,
    SERVICE_CHARGE_NOW,
    SERVICE_STOP_CHARGE_NOW,
)
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator

_LOGGER: logging.Logger = logging.getLogger(__package__)


class PodPointServiceException(HomeAssistantError):
    """Exception for Pod Point services."""


class PodPointServiceValidationError(PodPointServiceException, ServiceValidationError):
    """The action was called with input which cannot be used."""


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register services for the Pod Point integration."""

    async def async_charge_now_service(call: ServiceCall) -> None:
        coordinator = get_coordinator(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        await handle_charge_now(hass, coordinator, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_CHARGE_NOW,
        async_charge_now_service,
        schema=vol.Schema(
            {
                vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Optional(ATTR_HOURS): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=24)
                ),
                vol.Optional(ATTR_MINUTES): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=59)
                ),
                vol.Optional(ATTR_SECONDS): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=59)
                ),
            }
        ),
    )

    async def async_stop_charge_now_service(call: ServiceCall) -> None:
        coordinator = get_coordinator(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        await handle_stop_charge_now(hass, coordinator, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_CHARGE_NOW,
        async_stop_charge_now_service,
        schema=vol.Schema({vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string}),
    )


def get_coordinator(
    hass: HomeAssistant, config_entry_id: str
) -> PodPointDataUpdateCoordinator:
    """Get the coordinator for a loaded Pod Point config entry."""
    entry: PodPointConfigEntry | None = hass.config_entries.async_get_entry(
        config_entry_id
    )
    if entry is None or entry.domain != DOMAIN:
        raise PodPointServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_found"
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise PodPointServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )

    return entry.runtime_data


def get_only_pod(coordinator: PodPointDataUpdateCoordinator) -> Pod:
    """The actions only support accounts with a single pod."""
    pods: List[Pod] = coordinator.pods
    if len(pods) != 1:
        raise PodPointServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="single_pod_only",
            translation_placeholders={"count": str(len(pods))},
        )

    return pods[0]


async def handle_charge_now(
    hass: HomeAssistant, coordinator: PodPointDataUpdateCoordinator, call: ServiceCall
) -> None:
    """Handle the call for the add_product service."""
    api: PodPointClient = coordinator.api
    pod = get_only_pod(coordinator)

    hours = call.data.get(ATTR_HOURS, 0)
    minutes = call.data.get(ATTR_MINUTES, 0)
    seconds = call.data.get(ATTR_SECONDS, 0)

    hours_set = 0 < hours <= 24
    minutes_set = 0 < minutes <= 59
    seconds_set = 0 < seconds <= 59
    valid_time_passed = hours_set or minutes_set or seconds_set

    if valid_time_passed is False:
        raise PodPointServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_duration"
        )

    await coordinator.async_send_command(
        api.async_set_charge_override(
            pod=pod, hours=hours, minutes=minutes, seconds=seconds
        )
    )

    coordinator.last_message_at = datetime.now(timezone.utc)
    await coordinator.async_request_refresh()


async def handle_stop_charge_now(
    hass: HomeAssistant, coordinator: PodPointDataUpdateCoordinator, call: ServiceCall
) -> None:
    """Handle the call for the add_product service."""
    api: PodPointClient = coordinator.api
    pod = get_only_pod(coordinator)

    if not await coordinator.async_send_command(
        api.async_delete_charge_override(pod=pod)
    ):
        raise PodPointServiceException(
            translation_domain=DOMAIN, translation_key="command_rejected"
        )

    coordinator.last_message_at = datetime.now(timezone.utc)
    await coordinator.async_request_refresh()
