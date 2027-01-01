"""
Custom integration to integrate pod_point with Home Assistant.

For more details about this integration, please refer to
https://github.com/mattrayner/pod-point-home-assistant-component
"""

import logging
from datetime import timedelta
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from podpointclient.client import PodPointClient
from podpointclient.pod import Pod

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
from .coordinator import (
    SAVED_SCHEDULES_STORAGE_VERSION,
    PodPointConfigEntry,
    PodPointDataUpdateCoordinator,
    saved_schedules_storage_key,
)
from .migration import async_migrate_devices, async_remove_from_entry
from .services import async_register_services

_LOGGER: logging.Logger = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Refreshes in a row a pod must be missing from before its device is removed
STALE_REFRESHES = 3
ABSENCES = f"{DOMAIN}_absences"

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
            [StaticPathConfig(APP_IMAGE_URL_BASE, str(files_path), True)]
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
        # A reauthentication flow may already have replaced the credentials or token
        if (
            hass.config_entries.async_get_entry(entry.entry_id) is entry
            and entry.data.get(CONF_REFRESH_TOKEN) == refresh_token
            and entry.data[CONF_EMAIL] == email
            and entry.data[CONF_PASSWORD] == password
        ):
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
        on_refresh_token=save_refresh_token,
    )

    # Setup our data coordinator
    coordinator = PodPointDataUpdateCoordinator(
        hass,
        client=client,
        scan_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        config_entry=entry,
    )
    # Kept outside the coordinator, so counting carries on across reloads
    coordinator.absences = hass.data.setdefault(ABSENCES, {}).setdefault(
        entry.entry_id, {}
    )

    # Check the credentials we have and ensure that we can perform a refresh
    await coordinator.async_config_entry_first_refresh()

    # Given a successful inital refresh, store this coordinator for this specific config entry
    entry.runtime_data = coordinator

    # Before the platforms add entities, and before anything is treated as stale
    coordinator.device_identifiers = async_migrate_devices(
        hass, entry, coordinator.data
    )

    @callback
    def remove_stale_devices() -> None:
        _async_remove_stale_devices(hass, entry, coordinator)

    remove_stale_devices()
    # This also keeps polling with no entities, so a first pod is noticed
    entry.async_on_unload(coordinator.async_add_listener(remove_stale_devices))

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


def _is_current_device(device: dr.DeviceEntry, pods: list[Pod]) -> bool:
    """Does this device belong to one of these pods?"""
    # The name is always the PPID. The identifier is the firmware serial number,
    # which may be missing if the firmware could not be fetched this time.
    # Never match on None, which older releases could store as an identifier.
    known = {pod.ppid for pod in pods if pod.ppid}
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
    """Remove devices for pods which are no longer on the account.

    Called after each refresh. The API can leave a pod out of a single response,
    so it must be missing several times in a row.
    """
    # A failed or empty refresh tells us nothing, so is not counted
    if not coordinator.last_update_success or not coordinator.data:
        return
    # Entities are also updated between polls, which says nothing new about pods
    if not coordinator.uncounted_response:
        return
    coordinator.uncounted_response = False

    device_registry = dr.async_get(hass)
    present = coordinator.present_pods
    stale = [
        device
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        if not _is_current_device(device, present)
    ]
    # Missing pods are counted too, as they may not have a device
    missing = [f"pod_{pod_id}" for pod_id in coordinator.missing_pod_ids]
    counts: dict[str, int] = {
        key: coordinator.absences.get(key, 0) + 1
        for key in [device.id for device in stale] + missing
    }
    # Anything which has reappeared is dropped, so starts again from zero
    coordinator.absences.clear()
    coordinator.absences.update(counts)

    for device in stale:
        if counts[device.id] >= STALE_REFRESHES:
            async_remove_from_entry(device_registry, device, entry.entry_id)
            _async_pod_removed(hass, entry, device.name)

    # Its device may have been deleted by hand already
    removed = {device.name for device in stale}
    for pod in coordinator.data:
        if (
            counts.get(f"pod_{pod.id}", 0) >= STALE_REFRESHES
            and pod.ppid
            and pod.ppid not in removed
            and pod.id not in coordinator.forgotten_pod_ids
        ):
            _async_pod_removed(hass, entry, pod.ppid)

    # Reload to drop the pod and its entities
    if any(counts[key] >= STALE_REFRESHES for key in missing):
        hass.config_entries.async_schedule_reload(entry.entry_id)


def _other_loaded_entries(
    hass: HomeAssistant, entry: PodPointConfigEntry
) -> list[PodPointConfigEntry]:
    return [
        other
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id and other.state is ConfigEntryState.LOADED
    ]


@callback
def _async_pod_removed(
    hass: HomeAssistant, entry: PodPointConfigEntry, ppid: str | None
) -> None:
    """Tidy up after a pod, or hand it over to another account which has it too."""
    sharing = [
        other
        for other in _other_loaded_entries(hass, entry)
        if any(pod.ppid == ppid for pod in other.runtime_data.present_pods)
    ]
    if not sharing:
        ir.async_delete_issue(hass, DOMAIN, f"firmware_update_{ppid}")

    # Only one account can have the entities, so the others add them by reloading
    for other in sharing:
        hass.config_entries.async_schedule_reload(other.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> None:
    """Tidy up after an account, and let any others add the entities it shared."""
    hass.data.get(ABSENCES, {}).pop(entry.entry_id, None)
    await Store(
        hass,
        SAVED_SCHEDULES_STORAGE_VERSION,
        saved_schedules_storage_key(entry.entry_id),
    ).async_remove()
    others = _other_loaded_entries(hass, entry)
    kept = {pod.ppid for other in others for pod in other.runtime_data.present_pods}
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if device.name not in kept:
            ir.async_delete_issue(hass, DOMAIN, f"firmware_update_{device.name}")

    # The balance is shared too, even when no pod is
    for other in others:
        hass.config_entries.async_schedule_reload(other.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: PodPointConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let users delete a device which is no longer on the account."""
    # Without a response from Pod Point, there is no telling what is on the account
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return False

    if _is_current_device(device, coordinator.present_pods):
        return False

    coordinator.forgotten_pod_ids |= {
        pod.id for pod in coordinator.data or [] if _is_current_device(device, [pod])
    }
    if device.name:
        # Once Home Assistant has removed the device, or another account could not add
        # the entities which this one still has
        hass.loop.call_soon(_async_pod_removed, hass, entry, device.name)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(
        entry, entry.runtime_data.platforms
    )


async def async_reload_entry(hass: HomeAssistant, entry: PodPointConfigEntry) -> None:
    """Reload config entry."""
    # Go through Home Assistant so the entry is in the right state for the first refresh
    await hass.config_entries.async_reload(entry.entry_id)
