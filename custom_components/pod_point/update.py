"""Support for Pod Point sensors."""

from __future__ import annotations

from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityDescription,
    UpdateEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from podpointclient.pod import Pod

from .const import DOMAIN
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .entity import PodPointEntity

PARALLEL_UPDATES = 0

UPDATE_ENTITY_TYPES = UpdateEntityDescription(
    key="version",
    device_class=UpdateDeviceClass.FIRMWARE,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PodPointConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Setup update platform."""
    coordinator: PodPointDataUpdateCoordinator = entry.runtime_data
    # Handle coordinator offline on boot - no data will be populated
    if coordinator.online is False:
        return

    for i in range(len(coordinator.data)):
        async_add_entities(
            [PodUpdateEntity(coordinator, UPDATE_ENTITY_TYPES, entry, i)]
        )


class PodUpdateEntity(PodPointEntity, UpdateEntity):
    """Representation of a Pod Update entity."""

    coordinator: PodPointDataUpdateCoordinator
    _attr_has_entity_name = True
    _attr_supported_features = UpdateEntityFeature.RELEASE_NOTES
    _attr_device_class: UpdateDeviceClass | None = UpdateDeviceClass.FIRMWARE
    _attr_translation_key: str | None = "firmware_update"

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        description: UpdateEntityDescription,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, idx)
        self.coordinator = coordinator
        self.pod_id = idx
        self.config_entry = config_entry
        self.entity_description = description

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_update"

    @property
    def installed_version(self) -> str | None:
        """Version installed and in use."""
        if self.pod.firmware is None:
            return None

        return self.pod.firmware.firmware_version

    @property
    def latest_version(self) -> str | None:
        """Latest version available for install."""
        if self.pod.firmware is None or self.pod.firmware.firmware_version is None:
            return None

        return (
            f"{self.pod.firmware.firmware_version}_UPDATE_AVAILABLE"
            if self.pod.firmware.update_available
            else self.installed_version
        )

    @property
    def has_update(self) -> bool:
        """Home Assistant 2026.11+ asks this instead of comparing the versions."""
        return (
            self.installed_version is not None
            and self.latest_version is not None
            and self.pod.firmware is not None
            and bool(self.pod.firmware.update_available)
        )

    @property
    def release_summary(self) -> str | None:
        """Summary of the release, if an update is available."""
        return "A new firmware release is available." if self.has_update else None

    @property
    def pod(self) -> Pod:
        return self.coordinator.data[self.pod_id]

    def release_notes(self) -> str | None:
        """Return full release notes."""
        if self.pod.firmware is None:
            return None

        pod_name = self.pod.ppid or "your pod"
        return (
            f"A firmware update is available for {pod_name}."
            "\n\nExternal updating is not supported by the Pod Point APIs,"
            " please check the Pod Point mobile app for next steps."
            if self.pod.firmware.update_available
            else f"{pod_name} is up to date!"
        )
