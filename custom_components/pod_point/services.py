"""Services for the Pod Point integration."""

from decimal import Decimal, InvalidOperation
import logging
import math
from typing import Any, List

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
import homeassistant.helpers.config_validation as cv
from podpointclient.client import PodPointClient
from podpointclient.pod import Pod
import voluptuous as vol

from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DEVICE_ID,
    ATTR_HOURS,
    ATTR_MINUTES,
    ATTR_SECONDS,
    DOMAIN,
    SERVICE_CHARGE_NOW,
    SERVICE_STOP_CHARGE_NOW,
)
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator

_LOGGER: logging.Logger = logging.getLogger(__name__)


class PodPointServiceException(HomeAssistantError):
    """Exception for Pod Point services."""


class PodPointServiceValidationError(PodPointServiceException, ServiceValidationError):
    """The action was called with input which cannot be used."""


def _whole_number(value: Any) -> int:
    """Refuse fractions, as dropping them would make the charge shorter than asked."""
    if isinstance(value, bool):
        raise vol.Invalid("expected a whole number")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise vol.Invalid("expected a whole number")
        return int(value)
    if isinstance(value, str):
        try:
            number = Decimal(value)
        except InvalidOperation as exception:
            raise vol.Invalid("expected a whole number") from exception
        # Writing out a number such as 1e999999999 in full would take all the memory
        if (
            not number.is_finite()
            or number.adjusted() > 9
            or number != number.to_integral_value()
        ):
            raise vol.Invalid("expected a whole number")
        try:
            return int(number)
        except (ValueError, OverflowError) as exception:
            raise vol.Invalid("expected a whole number") from exception
    raise vol.Invalid("expected a whole number")


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register services for the Pod Point integration."""

    async def async_charge_now_service(call: ServiceCall) -> None:
        coordinator = get_call_coordinator(hass, call)
        await handle_charge_now(hass, coordinator, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_CHARGE_NOW,
        async_charge_now_service,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Optional(ATTR_DEVICE_ID): cv.string,
                vol.Optional(ATTR_HOURS): vol.All(
                    _whole_number, vol.Range(min=0, max=24)
                ),
                vol.Optional(ATTR_MINUTES): vol.All(
                    _whole_number, vol.Range(min=0, max=59)
                ),
                vol.Optional(ATTR_SECONDS): vol.All(
                    _whole_number, vol.Range(min=0, max=59)
                ),
            }
        ),
    )

    async def async_stop_charge_now_service(call: ServiceCall) -> None:
        coordinator = get_call_coordinator(hass, call)
        await handle_stop_charge_now(hass, coordinator, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_CHARGE_NOW,
        async_stop_charge_now_service,
        schema=vol.Schema(
            {
                vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
                vol.Optional(ATTR_DEVICE_ID): cv.string,
            }
        ),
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


def _validation_error(key: str, **placeholders: str) -> PodPointServiceValidationError:
    return PodPointServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


def get_call_coordinator(
    hass: HomeAssistant, call: ServiceCall
) -> PodPointDataUpdateCoordinator:
    """Get the coordinator for the account, or else the pod's device, in a call."""
    config_entry_id: str | None = call.data.get(ATTR_CONFIG_ENTRY_ID)
    device_id: str | None = call.data.get(ATTR_DEVICE_ID)

    if device_id is None:
        if config_entry_id is None:
            raise _validation_error("no_target")
        return get_coordinator(hass, config_entry_id)

    device_registry = dr.async_get(hass)
    if device_registry.async_get(device_id) is None:
        raise _validation_error("device_not_found")

    # Looked up from the entries, as how a device records them varies between releases
    entry_ids = [
        entry.entry_id
        for entry in hass.config_entries.async_entries(DOMAIN)
        if any(
            device.id == device_id
            for device in dr.async_entries_for_config_entry(
                device_registry, entry.entry_id
            )
        )
    ]
    if not entry_ids:
        raise _validation_error("device_not_pod_point")

    if config_entry_id is None:
        if len(entry_ids) > 1:
            raise _validation_error("device_on_several_accounts")
        return get_coordinator(hass, entry_ids[0])

    coordinator = get_coordinator(hass, config_entry_id)
    if config_entry_id not in entry_ids:
        raise _validation_error("device_wrong_entry")

    return coordinator


def get_target_pod(
    hass: HomeAssistant,
    coordinator: PodPointDataUpdateCoordinator,
    device_id: str | None,
) -> Pod:
    """Get the pod to command, which must have been in the latest response."""
    pods: List[Pod] = coordinator.pods

    if device_id is not None:
        device = dr.async_get(hass).async_get(device_id)
        assert device is not None
        matched: List[Pod] = []
        for pod in pods:
            if not pod.ppid:
                continue
            identifier = coordinator.device_identifiers.get(pod.ppid)
            if device.name == pod.ppid or (
                identifier is not None and (DOMAIN, identifier) in device.identifiers
            ):
                matched.append(pod)
        pods = matched
    # Missing pods are counted, so that a command never moves to another pod just
    # because one was left out of a response
    elif len(pods) > 1:
        raise _validation_error("choose_pod", count=str(len(pods)))
    elif not pods:
        raise _validation_error("no_pods")

    if (
        len(pods) != 1
        or coordinator.pods_unconfirmed
        or pods[0].id in coordinator.missing_pod_ids
    ):
        raise _validation_error("pod_missing")

    return pods[0]


async def handle_charge_now(
    hass: HomeAssistant, coordinator: PodPointDataUpdateCoordinator, call: ServiceCall
) -> None:
    """Handle the call for the add_product service."""
    api: PodPointClient = coordinator.api
    pod = get_target_pod(hass, coordinator, call.data.get(ATTR_DEVICE_ID))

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

    override = await coordinator.async_send_command(
        api.async_set_charge_override(
            pod=pod, hours=hours, minutes=minutes, seconds=seconds
        )
    )

    # Refresh even if unconfirmed, as the change may still have been made
    await coordinator.async_command_sent(pod)

    if override is None:
        raise PodPointServiceException(
            translation_domain=DOMAIN, translation_key="charge_now_unconfirmed"
        )


async def handle_stop_charge_now(
    hass: HomeAssistant, coordinator: PodPointDataUpdateCoordinator, call: ServiceCall
) -> None:
    """Handle the call for the add_product service."""
    api: PodPointClient = coordinator.api
    pod = get_target_pod(hass, coordinator, call.data.get(ATTR_DEVICE_ID))

    confirmed = await coordinator.async_send_command(
        api.async_delete_charge_override(pod=pod)
    )
    # Refresh even if unconfirmed, as the override may still have been removed
    await coordinator.async_command_sent(pod)
    if not confirmed:
        raise PodPointServiceException(
            translation_domain=DOMAIN, translation_key="command_rejected"
        )
