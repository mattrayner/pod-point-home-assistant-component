"""
Custom integration to integrate pod_point with Home Assistant.

For more details about this integration, please refer to
https://github.com/mattrayner/pod-point-home-assistant-component
"""

from datetime import timedelta
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from podpointclient.client import PodPointClient

from .const import (
    APP_IMAGE_URL_BASE,
    CONF_EMAIL,
    CONF_HTTP_DEBUG,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    DEFAULT_HTTP_DEBUG,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
    STARTUP_MESSAGE,
)
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .migration import async_migrate_devices
from .services import async_register_services

_LOGGER: logging.Logger = logging.getLogger(__package__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# pylint: disable=unused-argument


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions and static assets. YAML configuration is not supported."""
    _LOGGER.info(STARTUP_MESSAGE)

    async_register_services(hass)

    # Setup static image asset serving. These are unauthenticated, so the
    # directory must only ever contain public product images.
    if hass.http:
        files_path = Path(__file__).parent / "static"
        await hass.http.async_register_static_paths(
            [StaticPathConfig(APP_IMAGE_URL_BASE, str(files_path), False)]
        )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> bool:
    """Set up this integration using UI."""
    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]

    session = async_get_clientsession(hass)

    # If http debug is set, use that, or default
    try:
        http_debug = entry.options[CONF_HTTP_DEBUG]
    except KeyError:
        http_debug = DEFAULT_HTTP_DEBUG

    refresh_token = entry.data.get(CONF_REFRESH_TOKEN)

    @callback
    def save_refresh_token(new_token: str) -> None:
        nonlocal refresh_token
        # A reauthentication flow may already have replaced this client's token.
        if entry.data.get(CONF_REFRESH_TOKEN) == refresh_token:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: new_token}
            )
            refresh_token = new_token

    client = PodPointClient(
        username=email,
        password=password,
        session=session,
        http_debug=http_debug,
        refresh_token=refresh_token,
        on_refresh_token=save_refresh_token if refresh_token else None,
    )

    # Setup our data coordinator
    coordinator = PodPointDataUpdateCoordinator(
        hass,
        client=client,
        scan_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        config_entry=entry,
    )

    # Check the credentials we have and ensure that we can perform a refresh
    await coordinator.async_config_entry_first_refresh()

    # Given a successful inital refresh, store this coordinator for this specific config entry
    entry.runtime_data = coordinator

    # Before the platforms add entities, and before anything is treated as stale
    coordinator.device_identifiers = async_migrate_devices(
        hass, entry, coordinator.data
    )
    _async_remove_stale_devices(hass, entry, coordinator)

    # Keep polling even with no entities, so a first pod is noticed
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))

    # For every platform defined, check if the user has disabled it. If not, set it up
    for platform in PLATFORMS:
        if entry.options.get(platform, True):
            coordinator.platforms.append(platform)

    await hass.config_entries.async_forward_entry_setups(entry, coordinator.platforms)

    options = dict(entry.options)

    async def reload_on_options_change(
        hass: HomeAssistant, entry: PodPointConfigEntry
    ) -> None:
        if entry.options != options:
            await async_reload_entry(hass, entry)

    entry.async_on_unload(entry.add_update_listener(reload_on_options_change))

    return True


def _is_current_device(
    device: dr.DeviceEntry, coordinator: PodPointDataUpdateCoordinator
) -> bool:
    """Does this device still belong to a pod on the account?"""
    pods = coordinator.data or []
    # The name is always the PPID. The identifier is the firmware serial number,
    # which may be missing if the firmware could not be fetched this time.
    # Never match on None, which older releases could store as an identifier.
    known = {pod.ppid for pod in pods}
    known |= {
        pod.firmware.serial_number
        for pod in pods
        if pod.firmware and pod.firmware.serial_number
    }

    return device.name in known or any(
        domain == DOMAIN and identifier in known
        for domain, identifier in device.identifiers
    )


@callback
def _async_remove_stale_devices(
    hass: HomeAssistant,
    entry: PodPointConfigEntry,
    coordinator: PodPointDataUpdateCoordinator,
) -> None:
    """Remove devices for pods which are no longer on the account."""
    # An empty list is not trusted enough to remove everything
    if not coordinator.data:
        return

    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if not _is_current_device(device, coordinator):
            device_registry.async_remove_device(device.id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: PodPointConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let users delete a device which is no longer on the account."""
    return not _is_current_device(device, entry.runtime_data)


async def async_unload_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(
        entry, entry.runtime_data.platforms
    )


async def async_reload_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> None:
    """Reload config entry."""
    # Go through Home Assistant so the entry is in the right state for the first refresh
    await hass.config_entries.async_reload(entry.entry_id)
