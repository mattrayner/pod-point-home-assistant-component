"""Binary sensor platform for pod_point."""

import logging
from typing import Any, cast

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from podpointclient.pod import Pod

from .const import ATTR_CONNECTION_STATE_ONLINE, ATTR_STATE, ATTRIBUTION, DOMAIN
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .entity import PodPointEntity

_LOGGER: logging.Logger = logging.getLogger(__name__)

# Data is fetched by the coordinator, so entity updates need no limit
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PodPointConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Setup binary_sensor platform."""
    coordinator: PodPointDataUpdateCoordinator = entry.runtime_data
    # Handle coordinator offline on boot - no data will be populated
    if coordinator.online is False:
        return

    sensors: list[BinarySensorEntity] = []
    for i in range(len(coordinator.data)):
        cable_sensor = PodPointCableConnectionSensor(coordinator, entry, i)
        cable_sensor.pod_id = i
        sensors.append(cable_sensor)

        cloud_sensor = PodPointCloudConnectionSensor(coordinator, entry, i)
        cloud_sensor.pod_id = i
        sensors.append(cloud_sensor)

        availability_sensor = PodPointChargingAvailableSensor(coordinator, entry, i)
        availability_sensor.pod_id = i
        sensors.append(availability_sensor)

    async_add_devices(sensors)


class PodPointCableConnectionSensor(PodPointEntity, BinarySensorEntity):
    """pod_point cable connection class."""

    _attr_has_entity_name = True
    _attr_translation_key = "cable_status"
    _attr_device_class = BinarySensorDeviceClass.PLUG

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_cable_status"

    @property
    def available(self) -> bool:
        """Unavailable while the pod reports itself as not online."""
        status = self.pod.connectivity_status
        offline = status is not None and status.connectivity_status not in (
            None,
            ATTR_CONNECTION_STATE_ONLINE,
        )
        return super().available and not offline

    @property
    def is_on(self) -> bool:
        """Return true if the binary_sensor is on."""
        return self.connected


class PodPointCloudConnectionSensor(PodPointEntity, BinarySensorEntity):
    """pod_point cloud connection class."""

    _attr_has_entity_name = True
    _attr_translation_key = "cloud_connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_cloud_connection"

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary_sensor is on, or None if that is not known."""
        if (
            cast(Pod | None, self.pod) is None
            or self.pod.connectivity_status is None
            or self.pod.connectivity_status.connectivity_status is None
        ):
            return None

        return (
            self.pod.connectivity_status.connectivity_status
            == ATTR_CONNECTION_STATE_ONLINE
        )


class PodPointChargingAvailableSensor(PodPointEntity, BinarySensorEntity):
    """Whether charging is currently allowed based on overrides, smart mode, and schedules."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_available"

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charging_available"

    @property
    def is_on(self) -> bool | None:
        return self.availability.available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.availability
        connectivity = self.pod.connectivity_status
        evse = connectivity.evses[0] if connectivity and connectivity.evses else None
        offer = evse.energy_offer_status if evse else None
        return {
            # What the charger itself says, where the rest is worked out here
            "charger_offering_energy": offer.is_offering_energy if offer else None,
            "charger_reason": offer.reason if offer else None,
            "charger_until": (
                offer.until.isoformat() if offer and offer.until else None
            ),
            "source": info.source,
            "reason": info.reason,
            "available_from": (
                info.available_from.isoformat() if info.available_from else None
            ),
            "available_to": (
                info.available_to.isoformat() if info.available_to else None
            ),
            "schedules": info.schedules,
        }
