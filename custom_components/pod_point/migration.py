"""Device registry migration for pod_point.

Older releases could register a pod under its serial number, its PPID, or no
identifier at all, leaving several devices per pod or one shared by all pods.
Each pod is brought back to a single device, which is named after its PPID.
"""

import logging
from collections import Counter

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from podpointclient.pod import Pod

from .const import DOMAIN, NAME
from .coordinator import PodPointConfigEntry

_LOGGER: logging.Logger = logging.getLogger(__name__)


def _identifiers(device: dr.DeviceEntry) -> set[str | None]:
    """Our identifiers for a device. Older releases could store None."""
    return {identifier for domain, identifier in device.identifiers if domain == DOMAIN}


def _is_shared(device: dr.DeviceEntry, entry_id: str) -> bool:
    """Is another config entry linked to this device too?"""
    # From later releases a device only ever belongs to one config entry
    return getattr(device, "config_entry_id", None) is None and bool(
        device.config_entries - {entry_id}
    )


@callback
def async_remove_from_entry(
    device_registry: dr.DeviceRegistry, device: dr.DeviceEntry, entry_id: str
) -> None:
    """Remove a device, or only this entry from it if another entry uses it too."""
    if _is_shared(device, entry_id):
        # This also removes this entry's entities from the device, and no others
        device_registry.async_update_device(device.id, remove_config_entry_id=entry_id)
    else:
        device_registry.async_remove_device(device.id)


def _is_pod_entity(entity: er.RegistryEntry, pod: Pod) -> bool:
    prefix = f"{DOMAIN}_{pod.id}_{pod.ppid}"
    return entity.platform == DOMAIN and (
        entity.unique_id == prefix or entity.unique_id.startswith(f"{prefix}_")
    )


def _serial_numbers(pods: list[Pod]) -> dict[str, str]:
    """PPID to serial number, for the serial numbers which identify one pod."""
    ppids = {pod.ppid for pod in pods if pod.ppid}
    serials = {
        pod.ppid: pod.firmware.serial_number
        for pod in pods
        if pod.ppid and pod.firmware and pod.firmware.serial_number
    }
    counts = Counter(serials.values())
    return {
        ppid: serial
        for ppid, serial in serials.items()
        if counts[serial] == 1 and (serial not in ppids or serial == ppid)
    }


def _registered_identifiers(device: dr.DeviceEntry, ppid: str) -> list[str]:
    """Non-null identifiers on a device, preferring non-PPID identifiers over PPID."""
    return sorted(
        (identifier for identifier in _identifiers(device) if identifier is not None),
        key=lambda identifier: (identifier == ppid, identifier),
    )


def _keep_existing_identifier(
    device_registry: dr.DeviceRegistry,
    kept: dr.DeviceEntry,
    ppid: str,
    targets: dict[str, str],
) -> None:
    """Keep a device's current identifier when another entry owns the target."""
    if kept.name != ppid:
        device_registry.async_update_device(kept.id, name=ppid)
    if existing := _registered_identifiers(kept, ppid):
        targets[ppid] = existing[0]


@callback
def async_migrate_devices(
    hass: HomeAssistant, entry: PodPointConfigEntry, pods: list[Pod]
) -> dict[str, str]:
    """Leave one device per pod, and return the identifier to use for each PPID.

    A pod's serial number is used when known. Otherwise the identifier already
    registered is kept, so it does not change when the firmware is unavailable.
    Safe to run repeatedly.
    """
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)

    current = {pod.ppid: pod for pod in pods if pod.ppid}
    serials = _serial_numbers(pods)
    devices = [
        device
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        if _identifiers(device)
    ]
    by_id = {device.id: device for device in devices}
    # Another account's entities on a shared device are left alone
    entities = {
        device.id: [
            entity
            for entity in er.async_entries_for_device(
                entity_registry, device.id, include_disabled_entities=True
            )
            if entity.config_entry_id == entry.entry_id
        ]
        for device in devices
    }
    # A device with no identifier can be shared between accounts, so no pod takes it
    # over. Each account's pods are split from it, and the last one left keeps it
    split_from = {
        device.id
        for device in devices
        if _is_shared(device, entry.entry_id) and _identifiers(device) == {None}
    }

    # Which pod each device belongs to: by serial number, then PPID, then name
    claimed: dict[str, str] = {}
    for device in devices:
        identifiers = _identifiers(device)
        ppid = next(
            (ppid for ppid, serial in serials.items() if serial in identifiers),
            next((ppid for ppid in current if ppid in identifiers), device.name),
        )
        if ppid in current and device.id not in split_from:
            claimed[device.id] = ppid

    # The pod which each entity belongs to, from its unique id
    owners = {
        entity.entity_id: ppid
        for device in devices
        for entity in entities[device.id]
        for ppid, pod in current.items()
        if _is_pod_entity(entity, pod)
    }

    # A pod without a device of its own takes over one nobody else has a claim to
    for ppid in current:
        if ppid not in claimed.values():
            for device in devices:
                if device.id not in claimed.keys() | split_from and any(
                    owners.get(entity.entity_id) == ppid
                    for entity in entities[device.id]
                ):
                    claimed[device.id] = ppid

    keepers: dict[str, str] = {}
    targets: dict[str, str] = {}
    leftovers: list[str] = []
    for ppid in current:
        serial = serials.get(ppid)
        candidates = sorted(
            (device for device in devices if claimed.get(device.id) == ppid),
            key=lambda device: (
                serial is not None and serial in _identifiers(device),
                bool(_identifiers(device) - {None, ppid}),
                serial is None and ppid in _identifiers(device),
                bool(
                    device.area_id
                    or device.name_by_user
                    or device.labels
                    or device.disabled_by is dr.DeviceEntryDisabler.USER
                ),
                len(entities[device.id]),
            ),
            reverse=True,
        )
        # Devices shared with this pod, which it has to be split from
        shared = [
            device
            for device in devices
            if claimed.get(device.id) != ppid
            and any(
                owners.get(entity.entity_id) == ppid for entity in entities[device.id]
            )
        ]

        registered = _registered_identifiers(candidates[0], ppid) if candidates else []
        targets[ppid] = serial or (registered[0] if registered else ppid)

        if candidates:
            keeper = candidates[0]
            leftovers.extend(device.id for device in candidates[1:])
        elif shared:
            keeper = device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, targets[ppid])},
                manufacturer=NAME,
                name=ppid,
            )
        else:
            continue

        keepers[ppid] = keeper.id
        _async_carry_over(device_registry, keeper, candidates[1:], shared, entities)

    for device in devices:
        for entity in entities[device.id]:
            owner = owners.get(entity.entity_id, claimed.get(device.id))
            if owner is None or keepers[owner] == device.id:
                continue
            _async_move_entity(hass, entity, keepers[owner])

    # Their entities have all been moved. Removing them first frees the identifiers
    for device_id in leftovers:
        _LOGGER.debug("Removing duplicate device %s", device_id)
        async_remove_from_entry(device_registry, by_id[device_id], entry.entry_id)

    for device_id in split_from:
        # Anything still here belongs to a missing pod, so is left to the stale cleanup
        if not any(
            entity.config_entry_id == entry.entry_id
            for entity in er.async_entries_for_device(
                entity_registry, device_id, include_disabled_entities=True
            )
        ):
            async_remove_from_entry(device_registry, by_id[device_id], entry.entry_id)

    collision_error = getattr(dr, "DeviceIdentifierCollisionError", None)
    for ppid, device_id in keepers.items():
        kept = device_registry.async_get(device_id)
        assert isinstance(kept, dr.DeviceEntry)
        wanted = {
            identifier for identifier in kept.identifiers if identifier[0] != DOMAIN
        } | {(DOMAIN, targets[ppid])}
        if wanted != kept.identifiers or kept.name != ppid:
            if (
                wanted != kept.identifiers
                and getattr(kept, "config_entry_id", None) is None
                and (
                    colliding := device_registry.async_get_device(
                        identifiers={(DOMAIN, targets[ppid])}
                    )
                )
                is not None
                and colliding.id != device_id
            ):
                _keep_existing_identifier(device_registry, kept, ppid, targets)
                continue
            try:
                device_registry.async_update_device(
                    device_id, new_identifiers=wanted, name=ppid
                )
            except Exception as err:
                if collision_error is None or not isinstance(err, collision_error):
                    raise
                _keep_existing_identifier(device_registry, kept, ppid, targets)

    return targets


@callback
def _async_carry_over(
    device_registry: dr.DeviceRegistry,
    keeper: dr.DeviceEntry,
    duplicates: list[dr.DeviceEntry],
    shared: list[dr.DeviceEntry],
    entities: dict[str, list[er.RegistryEntry]],
) -> None:
    """Copy the user's settings to a device which does not have them."""
    donors = duplicates + shared
    # A device can refer to an area or label which has since been deleted, and
    # Home Assistant refuses to copy it
    areas = ar.async_get(device_registry.hass)
    label_registry = lr.async_get(device_registry.hass)

    def valid_area(device: dr.DeviceEntry) -> str | None:
        if device.area_id and areas.async_get_area(device.area_id):
            return device.area_id
        return None

    def valid_labels(device: dr.DeviceEntry) -> set[str]:
        return {
            label for label in device.labels if label_registry.async_get_label(label)
        }

    area_id = valid_area(keeper) or next(
        (area for device in donors if (area := valid_area(device))),
        None,
    )
    # A shared device's name only suits the pod which keeps it
    name_by_user = keeper.name_by_user or next(
        (device.name_by_user for device in duplicates if device.name_by_user), None
    )
    labels = valid_labels(keeper) or next(
        (donor_labels for device in donors if (donor_labels := valid_labels(device))),
        set(),
    )
    disabled_by = keeper.disabled_by
    # Only a keeper which was not in use takes on the disabled state
    if not entities.get(keeper.id) and any(
        device.disabled_by is dr.DeviceEntryDisabler.USER and entities[device.id]
        for device in donors
    ):
        disabled_by = disabled_by or dr.DeviceEntryDisabler.USER

    if (
        area_id == keeper.area_id
        and name_by_user == keeper.name_by_user
        and labels == keeper.labels
        and disabled_by == keeper.disabled_by
    ):
        return

    device_registry.async_update_device(
        keeper.id,
        area_id=area_id,
        name_by_user=name_by_user,
        labels=labels,
        disabled_by=disabled_by,
    )


@callback
def _async_move_entity(
    hass: HomeAssistant, entity: er.RegistryEntry, device_id: str
) -> None:
    """Move an entity, keeping its disabled state in step with its new device."""
    device = dr.async_get(hass).async_get(device_id)
    assert device is not None

    disabled_by = entity.disabled_by
    if device.disabled and disabled_by is None:
        disabled_by = er.RegistryEntryDisabler.DEVICE
    elif not device.disabled and disabled_by is er.RegistryEntryDisabler.DEVICE:
        disabled_by = None

    er.async_get(hass).async_update_entity(
        entity.entity_id, device_id=device_id, disabled_by=disabled_by
    )
