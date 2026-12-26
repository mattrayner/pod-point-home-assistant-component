"""Sensor platform for pod_point."""

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfEnergy,
    UnitOfTime,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from podpointclient.charge_mode import ChargeMode
from podpointclient.charge_override import ChargeOverride
from podpointclient.connectivity_status import Evse
from podpointclient.pod import Pod
from podpointclient.user import User

from .const import (
    ATTR_STATE,
    ATTR_STATE_AVAILABLE,
    ATTR_STATE_CHARGE_OVERRIED,
    ATTR_STATE_CHARGING,
    ATTR_STATE_CONNECTED_WAITING,
    ATTR_STATE_IDLE,
    ATTR_STATE_OUT_OF_SERVICE,
    ATTR_STATE_PENDING,
    ATTR_STATE_SUSPENDED_EV,
    ATTR_STATE_SUSPENDED_EVSE,
    ATTR_STATE_UNAVAILABLE,
    ATTR_STATE_WAITING,
    ATTRIBUTION,
    DOMAIN,
)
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
    """Setup sensor platform."""
    coordinator: PodPointDataUpdateCoordinator = entry.runtime_data
    # Handle coordinator offline on boot - no data will be populated
    if coordinator.online is False:
        return

    sensors: list[SensorEntity] = []

    for i in range(len(coordinator.data)):
        pps = PodPointSensor(coordinator, entry, i)
        ppcts = PodPointChargeTimeSensor(coordinator, entry, i)
        pptes = PodPointTotalEnergySensor(coordinator, entry, i)
        ppces = PodPointCurrentEnergySensor(coordinator, entry, i)
        ppsss = PodPointSignalStrengthSensor(coordinator, entry, i)
        pplmrs = PodPointLastMessageReceivedSensor(coordinator, entry, i)
        pptcs = PodPointTotalCostSensor(coordinator, entry, i)
        pplcccs = PodPointLastCompleteChargeCostSensor(coordinator, entry, i)
        charge_mode = PodPointChargeModeEntity(coordinator, entry, i)
        charge_override = PodPointChargeOverrideEntity(coordinator, entry, i)
        charge_schedule = PodPointChargeScheduleSensor(coordinator, entry, i)
        available_from = PodPointChargingAvailableFromSensor(coordinator, entry, i)
        available_to = PodPointChargingAvailableToSensor(coordinator, entry, i)

        sensors.append(pps)
        sensors.append(ppcts)
        sensors.append(pptes)
        sensors.append(ppces)
        sensors.append(ppsss)
        sensors.append(pplmrs)
        sensors.append(pptcs)
        sensors.append(pplcccs)
        sensors.append(charge_mode)
        sensors.append(charge_override)
        sensors.append(charge_schedule)
        sensors.append(available_from)
        sensors.append(available_to)

    # The balance belongs to the account, so there is only one however many pods
    if coordinator.user and coordinator.user.account:
        sensors.append(PodPointAccountBalanceEntity(coordinator, entry))
    else:
        _async_add_balance_later(coordinator, entry, async_add_devices)

    async_add_devices(sensors)
    _async_add_vehicles(coordinator, entry, async_add_devices)


@callback
def _async_add_vehicles(
    coordinator: PodPointDataUpdateCoordinator,
    entry: PodPointConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Add the vehicle sensors of each pod, now or once it is linked to a vehicle."""
    added: set[int | None] = set()

    @callback
    def add_vehicles() -> None:
        sensors: list[SensorEntity] = []
        for i, pod in enumerate(coordinator.data or []):
            if pod.vehicle is not None and pod.id not in added:
                added.add(pod.id)
                sensors.append(PodPointVehicleBatterySensor(coordinator, entry, i))
                sensors.append(PodPointVehicleChargeLimitSensor(coordinator, entry, i))
        if sensors:
            async_add_devices(sensors)

    add_vehicles()
    entry.async_on_unload(coordinator.async_add_listener(add_vehicles))


@callback
def _async_add_balance_later(
    coordinator: PodPointDataUpdateCoordinator,
    entry: PodPointConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Add the balance once the account, which could not be fetched, has been."""

    unsubscribe: list[CALLBACK_TYPE] = []

    # Called once the balance is added, and again on unload. Home Assistant's own
    # remover raises the second time
    @callback
    def remove_listener() -> None:
        while unsubscribe:
            unsubscribe.pop()()

    @callback
    def add_balance() -> None:
        if coordinator.user and coordinator.user.account:
            remove_listener()
            async_add_devices([PodPointAccountBalanceEntity(coordinator, entry)])

    unsubscribe.append(coordinator.async_add_listener(add_balance))
    entry.async_on_unload(remove_listener)


class PodPointSensor(
    PodPointEntity,
    SensorEntity,
):
    """pod_point Sensor class."""

    _attr_options: list[str] | None = [  # noqa: RUF012
        ATTR_STATE_AVAILABLE,
        ATTR_STATE_UNAVAILABLE,
        ATTR_STATE_CHARGING,
        ATTR_STATE_OUT_OF_SERVICE,
        ATTR_STATE_WAITING,
        ATTR_STATE_CONNECTED_WAITING,
        ATTR_STATE_SUSPENDED_EV,
        ATTR_STATE_SUSPENDED_EVSE,
        ATTR_STATE_IDLE,
        ATTR_STATE_PENDING,
        ATTR_STATE_CHARGE_OVERRIED,
    ]
    _attr_translation_key = "status"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_status"

    @property
    def native_value(self) -> str | float | None:
        """Return the native value of the sensor."""
        state: str | None = self.extra_state_attributes.get(ATTR_STATE, None)
        # An ENUM sensor raises on a value outside its options, so report unknown
        if state not in (self.options or []):
            return None

        return state

    @property
    def entity_picture(self) -> str | None:
        return self.image


class PodPointChargeTimeSensor(
    PodPointEntity,
    SensorEntity,
):
    """pod_point Sensor class."""

    _attr_has_entity_name = True
    _attr_translation_key = "completed_charge_time"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    # As with the total energy, not TOTAL_INCREASING
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charge_time"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        seconds = self.native_value
        if seconds is None:
            return {"raw": None, "formatted": None, "long": None}

        return {
            "raw": seconds,
            "formatted": str(timedelta(seconds=seconds)),
            "long": self._td_format(timedelta(seconds=seconds)),
        }

    @property
    def native_value(self) -> int | None:
        """Return the native value of the sensor."""
        if not self.charges_loaded:
            return None

        return self.pod.total_charge_seconds

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointSignalStrengthSensor(
    PodPointEntity,
    SensorEntity,
):
    """pod_point Signal Strength sensor class."""

    _attr_translation_key = "signal_strength"
    _attr_has_entity_name = True
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        super().__init__(coordinator, config_entry=config_entry, idx=idx)
        self.__update_attrs()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.__update_attrs()
        self.async_write_ha_state()

    def __update_attrs(self) -> None:
        signal_strength = self.__signal_strength()
        connection_quality = self.__connection_quality()

        attrs = {
            "attribution": ATTRIBUTION,
            "integration": DOMAIN,
            "signal_strength": signal_strength,
            "connection_quality": connection_quality,
        }

        self.extra_attrs = attrs

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_signal_strength"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.extra_attrs

    @property
    def native_value(self) -> int | None:
        """Return the native value of the sensor."""
        value: int | None = self.extra_state_attributes["signal_strength"]
        return value

    @property
    def native_unit_of_measurement(self) -> str:
        return SIGNAL_STRENGTH_DECIBELS_MILLIWATT

    @property
    def entity_picture(self) -> str | None:
        return None

    def __connectivity_state(self) -> Evse.ConnectivityState | None:
        status = self.pod.connectivity_status
        if status is None or not status.evses or status.evses[0] is None:
            return None

        return status.evses[0].connectivity_state

    def __signal_strength(self) -> int | None:
        state = self.__connectivity_state()
        return None if state is None else state.signal_strength

    def __connection_quality(self) -> int | None:
        state = self.__connectivity_state()
        return None if state is None else state.connection_quality


class PodPointLastMessageReceivedSensor(
    PodPointEntity,
    SensorEntity,
):
    """pod_point Last Message Received sensor class."""

    _attr_translation_key = "last_message_received"
    _attr_has_entity_name = True
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        super().__init__(coordinator, config_entry=config_entry, idx=idx)
        self.__update_attrs()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.__update_attrs()
        self.async_write_ha_state()

    def __update_attrs(self) -> None:
        attrs = {
            "attribution": ATTRIBUTION,
            "integration": DOMAIN,
            "last_message_received": self.pod.last_message_at,
        }

        self.extra_attrs = attrs

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_last_message_at"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.extra_attrs

    @property
    def native_value(self) -> datetime | None:
        """Return the native value of the sensor."""
        return self.pod.last_message_at

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointTotalEnergySensor(PodPointSensor):
    """pod_point total energy Sensor class."""

    # Override the options from PodPointSensor, prevents an error as this sensor is an 'energy' type
    _attr_options = None
    _attr_translation_key = "total_energy"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    # Not TOTAL_INCREASING, which would count a recovery from a low value as new energy
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        super().__init__(coordinator, config_entry=config_entry, idx=idx)
        self.previous_total = self.pod.total_kwh if self.charges_loaded else None
        self.total_kwh_diff = None if self.previous_total is None else 0.0
        self.__update_attrs()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.__update_attrs()
        self.async_write_ha_state()

    def __update_attrs(self) -> None:
        pod: Pod = self.pod

        new_total = self.pod.total_kwh if self.charges_loaded else None
        if new_total is None:
            self.total_kwh_diff = None
        else:
            previous = self.previous_total
            self.total_kwh_diff = 0.0 if previous is None else new_total - previous
            self.previous_total = new_total

        attrs = {
            "attribution": ATTRIBUTION,
            "id": pod.id,
            "integration": DOMAIN,
            "suggested_area": "Outside",
            "total_kwh": new_total,
            "total_kwh_difference": self.total_kwh_diff,
            "current_kwh": pod.current_kwh if self.charges_loaded else None,
        }

        self.extra_attrs = attrs

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the state attributes."""
        return self.extra_attrs

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_total_energy"

    @property
    def native_value(self) -> float | None:
        if not self.charges_loaded:
            return None

        return self.pod.total_kwh

    @property
    def entity_picture(self) -> str | None:
        return None

    @property
    def is_on(self) -> bool:
        """This sensor is on when the given pod is connected to a vehicle"""
        return self.connected


class PodPointCurrentEnergySensor(PodPointTotalEnergySensor):
    """pod_point current charge energy Sensor class."""

    _attr_has_entity_name = True
    _attr_translation_key = "current_energy"
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_current_charge_energy"

    @property
    def native_value(self) -> float | None:
        if not self.charges_loaded:
            return None

        return self.pod.current_kwh

    @property
    def last_reset(self) -> datetime | None:
        # A time which moves on every update would start a new cycle each time
        if len(self.pod.charges) <= 0:
            return None

        # Get the most recent charge
        charge = self.pod.charges[0]
        # current_kwh drops back to 0 once a charge ends, which is a new reset
        if charge.ends_at is not None:
            return charge.ends_at

        if charge.starts_at is None:
            return None

        return charge.starts_at - timedelta(seconds=10)


class PodPointChargeModeEntity(
    PodPointEntity,
    SensorEntity,
):
    """pod_point charge mode sensor class."""

    _attr_options = [  # noqa: RUF012
        ChargeMode.MANUAL,
        ChargeMode.SMART,
        ChargeMode.OVERRIDE,
        ChargeMode.SCHEDULED,
    ]
    _attr_has_entity_name = True
    _attr_translation_key = "charge_mode"
    _attr_device_class = SensorDeviceClass.ENUM

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charge_mode"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        charge_override = None
        if self.pod.charge_override is not None:
            charge_override = self.pod.charge_override.dict

        return {"charge_override": charge_override}

    @property
    def native_value(self) -> str | None:
        """Return the native value of the sensor."""
        return self.pod.charge_mode

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointChargeOverrideEntity(
    PodPointEntity,
    SensorEntity,
):
    """pod_point charge mode sensor class."""

    _attr_has_entity_name = True
    _attr_translation_key = "charge_override_end_time"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_override_end_time"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        charge_override = None
        if self.pod.charge_override is not None:
            charge_override = self.pod.charge_override.dict

        return {"charge_override": charge_override}

    @property
    def native_value(self) -> datetime | None:
        """Return the native value of the sensor."""
        value = None
        override: ChargeOverride | None = self.pod.charge_override

        # Pod Point can still return a boost for a while after it has ended
        if override is not None and override.active:
            value = override.ends_at

        return value

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointCostEntity(PodPointEntity):
    """A cost, in the currency of the account."""

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        self._last_currency: str | None = None
        self._account_loaded: bool = False
        super().__init__(coordinator, config_entry, idx)

    @property
    def account_loaded(self) -> bool:
        """Has the account been loaded? Until then the currency is only a guess."""
        user = self.coordinator.user
        if user and user.account:
            self._account_loaded = True

        return self._account_loaded

    @property
    def currency(self) -> str:
        """Which currency type are we returning?"""
        user = self.coordinator.user
        if user and user.account and user.account.currency:
            self._last_currency = str(user.account.currency)

        # A response without the user must not change the unit
        return self._last_currency or self.coordinator.hass.config.currency


class PodPointTotalCostSensor(
    PodPointCostEntity,
    SensorEntity,
):
    """pod_point total cost sensor class."""

    _attr_has_entity_name = True
    _attr_translation_key = "total_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_total_cost"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        raw = self.pod.total_cost if self.charges_loaded else None
        cost_as_pounds = None if raw is None or not self.account_loaded else raw / 100

        return {
            "raw": raw,
            "amount": cost_as_pounds,
            "currency": self.currency,
            "formatted": (
                None if cost_as_pounds is None else f"{cost_as_pounds} {self.currency}"
            ),
        }

    @property
    def native_value(self) -> float | None:
        """Return the native value of the sensor."""
        value: float | None = self.extra_state_attributes["amount"]
        return value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit for this sensor."""
        if not self.account_loaded:
            return None
        return self.currency

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointLastCompleteChargeCostSensor(
    PodPointCostEntity,
    SensorEntity,
):
    """pod_point cost of last complete charge sensor class."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_completed_charge_cost"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_last_complete_charge_cost"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        raw: int | None = getattr(self.pod, "last_charge_cost", None)
        cost_as_pounds = None if raw is None or not self.account_loaded else raw / 100

        return {
            "raw": raw,
            "amount": cost_as_pounds,
            "currency": self.currency,
            "formatted": (
                None if cost_as_pounds is None else f"{cost_as_pounds} {self.currency}"
            ),
        }

    @property
    def native_value(self) -> float | None:
        """Return the native value of the sensor."""
        value: float | None = self.extra_state_attributes["amount"]
        return value

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit for this sensor."""
        if not self.account_loaded:
            return None
        return self.currency

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointAccountBalanceEntity(
    CoordinatorEntity[PodPointDataUpdateCoordinator], SensorEntity
):
    """Pod Point Balance Entity"""

    _attr_translation_key = "account_balance"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"preferences"})

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
    ) -> None:
        super().__init__(coordinator, context=config_entry)
        self.__update_attrs()

    @property
    def native_value(self) -> float | None:
        """Return the value of the balance sensor"""
        return self.balance

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit for this sensor."""
        if self.user is None or self.user.account is None:
            return None

        return self.user.account.currency

    def __update_attrs(self) -> None:
        user = self.user
        if self.available is False or user is None or user.account is None:
            return

        # Only these are copied, the rest of the user data is personal
        attrs = {
            "attribution": ATTRIBUTION,
            "integration": DOMAIN,
            "role": user.role,
            "hasHomeCharge": user.hasHomeCharge,
            "locale": user.locale,
            "preferences": [preference.dict for preference in user.preferences],
            "account": {
                "balance": user.account.balance,
                "currency": user.account.currency,
            },
        }
        self._attr_extra_state_attributes = attrs

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.__update_attrs()
        self.async_write_ha_state()

    @property
    def user(self) -> User | None:
        """Return the underlying pod that drives this entity"""
        user: User | None = self.coordinator.user
        return user

    @property
    def uuid(self) -> str | None:
        """Return the user uuid"""
        if self.user is None or self.user.account is None:
            return None

        return self.user.account.uid

    @property
    def balance(self) -> float | None:
        """Return a balance float"""
        if self.user is None or self.user.account is None:
            return None

        raw_balance = self.user.account.balance

        if raw_balance is None:
            return None

        return raw_balance / 100

    @property
    def unique_id(self) -> str | None:
        """Return a unique ID to use for this entity."""
        return self.uuid

    @property
    def available(self) -> bool:
        typed_coordinator: PodPointDataUpdateCoordinator = self.coordinator
        return (
            super().available
            and typed_coordinator.online is True
            and self.user is not None
            and self.user.account is not None
        )


class PodPointChargeScheduleSensor(PodPointEntity, SensorEntity):
    """Summary of the pod's configured charging schedule."""

    _attr_has_entity_name = True
    _attr_translation_key = "charge_schedule"

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charge_schedule"

    @property
    def native_value(self) -> str:
        return self.availability.schedule_summary

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.availability
        return {
            "source": info.source,
            "schedules": info.schedules,
        }

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointChargingAvailableFromSensor(PodPointEntity, SensorEntity):
    """Timestamp when charging is (or next becomes) available."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_available_from"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charging_available_from"

    @property
    def native_value(self) -> datetime | None:
        return self.availability.available_from

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.availability
        return {"source": info.source, "reason": info.reason}

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointChargingAvailableToSensor(PodPointEntity, SensorEntity):
    """Timestamp when the current or next charging window ends."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_available_to"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charging_available_to"

    @property
    def native_value(self) -> datetime | None:
        return self.availability.available_to

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.availability
        return {"source": info.source, "reason": info.reason}

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointVehicleSensor(PodPointEntity, SensorEntity):
    """What the manufacturer of the vehicle linked to a pod last reported about it."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class: SensorStateClass | None = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        vehicle = self.pod.vehicle
        updated = vehicle.last_updated if vehicle else None
        return {"reported_at": updated.isoformat() if updated else None}

    @property
    def entity_picture(self) -> str | None:
        return None


class PodPointVehicleBatterySensor(PodPointVehicleSensor):
    """The battery level of the vehicle.

    It has no battery device class, or Home Assistant would show it as the pod's own.
    """

    _attr_translation_key = "vehicle_battery"

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_vehicle_battery"

    @property
    def native_value(self) -> float | None:
        """Return the native value of the sensor."""
        return self.pod.vehicle.battery_level if self.pod.vehicle else None


class PodPointVehicleChargeLimitSensor(PodPointVehicleSensor):
    """The battery level at which the vehicle stops charging."""

    _attr_translation_key = "vehicle_charge_limit"
    _attr_state_class = None

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_vehicle_charge_limit"

    @property
    def native_value(self) -> float | None:
        """Return the native value of the sensor."""
        return self.pod.vehicle.charge_limit if self.pod.vehicle else None
