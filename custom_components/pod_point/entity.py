"""PodPointEntity class"""

from datetime import datetime, timedelta
import logging
from typing import Any, Dict, List

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from podpointclient.charge_mode import ChargeMode
from podpointclient.charge_override import ChargeOverride
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule

from .const import (
    APP_IMAGE_URL_BASE,
    ATTR_STATE,
    ATTR_STATE_AVAILABLE,
    ATTR_STATE_CHARGING,
    ATTR_STATE_CONNECTED_WAITING,
    ATTR_STATE_IDLE,
    ATTR_STATE_PENDING,
    ATTR_STATE_RANKING,
    ATTR_STATE_SUSPENDED_EV,
    ATTR_STATE_SUSPENDED_EVSE,
    ATTR_STATE_WAITING,
    ATTRIBUTION,
    CHARGING_FLAG,
    DOMAIN,
    NAME,
)
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .schedule import (
    BLOCKING_WINDOW,
    SOURCE_SMART_CHARGING,
    ChargingAvailability,
    compute_charging_availability,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)

# The parts of a pod which are put on the state, where any user can read them and the
# recorder stores them. Anything else, such as the home's location and the name and
# description the owner gave the pod, is personal data or not known to be safe.
POD_ATTRIBUTES = (
    "id",
    "ppid",
    "payg",
    "home",
    "public",
    "evZone",
    "commissioned_at",
    "created_at",
    "last_contact_at",
    "contactless_enabled",
    "unit_id",
    "timezone",
    "model",
    "price",
    "statuses",
    "unit_connectors",
    "charge_schedules",
    "total_kwh",
    "total_charge_seconds",
    "current_kwh",
    "total_cost",
    "firmware",
    "charge_override",
    "offering_energy",
    "last_message_at",
    "charging_state",
    "connectivity_status",
)


def _pod_attributes(pod: Pod) -> Dict[str, Any]:
    """Pick the attributes of a pod which are safe to put on the state."""
    data = pod.dict
    attrs = {key: data[key] for key in POD_ATTRIBUTES if key in data}

    attrs["charge_schedules"] = [
        {key: value for key, value in schedule.items() if key != "uid"}
        for schedule in data["charge_schedules"]
    ]
    if data["firmware"] is not None:
        attrs["firmware"] = {
            key: value
            for key, value in data["firmware"].items()
            if key != "serial_number"
        }

    return attrs


class PodPointEntity(CoordinatorEntity[PodPointDataUpdateCoordinator]):
    """Pod Point Entity"""

    # Bulky or constantly changing, so kept out of the recorder's history
    _unrecorded_attributes = frozenset(
        {
            "charge_override",
            "charge_schedules",
            "connectivity_status",
            "firmware",
            "last_contact_at",
            "last_message_at",
            "last_message_received",
            "model",
            "price",
            "schedules",
            "statuses",
            "unit_connectors",
        }
    )

    def __init__(
        self,
        coordinator: PodPointDataUpdateCoordinator,
        config_entry: PodPointConfigEntry,
        idx: int,
    ) -> None:
        super().__init__(coordinator)
        self.pod_id = idx
        self.config_entry = config_entry
        self.extra_attrs: Dict[str, Any] = {}

        self.__update_attrs()

    def __update_attrs(self) -> None:
        pod: Pod = self.pod
        # Kept so that everything an entity reports is from the same moment
        self.availability: ChargingAvailability = compute_charging_availability(pod)

        attrs = {
            "attribution": ATTRIBUTION,
            "id": pod.id,
            "integration": DOMAIN,
            "suggested_area": "Outside",
            "total_kwh": pod.total_kwh,
            "total_charge_seconds": pod.total_charge_seconds,
            "current_kwh": pod.current_kwh,
            "charge_mode": pod.charge_mode,
        }

        attrs.update(_pod_attributes(pod))

        # The lifetime totals are unknown, not zero, until the history is loaded
        if not self.charges_loaded:
            for key in ("total_kwh", "total_charge_seconds", "total_cost"):
                if key in attrs:
                    attrs[key] = None

        state = None
        for status in pod.statuses:
            state = self.compare_state(state, status.key_name)

        is_available_state = (state == ATTR_STATE_AVAILABLE) or (
            state == ATTR_STATE_IDLE
        )
        is_charging_state = state == ATTR_STATE_CHARGING
        is_override_charge_mode = pod.charge_mode == ChargeMode.OVERRIDE
        is_manual_charge_mode = pod.charge_mode == ChargeMode.MANUAL
        charging_not_allowed = self.charging_allowed is False
        should_be_waiting_state = is_available_state and charging_not_allowed
        # The car can be charging outside the schedule, for example from solar
        is_actually_charging = (pod.charging_state or "").lower() == ATTR_STATE_CHARGING
        should_be_connected_waiting_state = (
            is_charging_state and charging_not_allowed and not is_actually_charging
        )
        should_be_available = is_available_state and (
            is_override_charge_mode or is_manual_charge_mode
        )
        should_be_charging = is_charging_state and (
            is_override_charge_mode or is_manual_charge_mode
        )
        should_be_suspended_ev = is_charging_state and (
            pod.charging_state == ATTR_STATE_SUSPENDED_EV
        )
        should_be_suspended_evse = is_charging_state and (
            pod.charging_state == ATTR_STATE_SUSPENDED_EVSE
        )
        command_sent_at = self.coordinator.command_sent_at.get(pod.id)
        should_be_pending = (
            command_sent_at is not None
            and self.pod.last_message_at is not None
            and command_sent_at > self.pod.last_message_at
        )

        if should_be_waiting_state:
            state = ATTR_STATE_WAITING

        if should_be_connected_waiting_state:
            state = ATTR_STATE_CONNECTED_WAITING

        # Pod should be available if pod is available and state is overriden, or manual charge mode
        if should_be_available:
            state = ATTR_STATE_AVAILABLE

        # Pod should be charging if pod is charging and state is overriden, or manual charge mode
        if should_be_charging:
            state = ATTR_STATE_CHARGING

        # Pod should be suspended evse if pod is charging and connectivity status is suspended evse
        if should_be_suspended_evse:
            state = ATTR_STATE_SUSPENDED_EVSE

        # Pod should be suspended ev if pod is charging and connectivity status is suspended ev
        if should_be_suspended_ev:
            state = ATTR_STATE_SUSPENDED_EV

        # Should this pod be pending?
        if should_be_pending:
            state = ATTR_STATE_PENDING

        attrs[ATTR_STATE] = state

        self._attr_state = state

        self.extra_attrs = attrs

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.__update_attrs()
        self.async_write_ha_state()

    @property
    def pod(self) -> Pod:
        """Return the underlying pod that drives this entity"""
        pod: Pod = self.coordinator.data[self.pod_id]
        return pod

    @property
    def unique_id(self) -> str:
        """Return a unique ID to use for this entity."""
        if self.pod.id:
            return f"{DOMAIN}_{self.pod.id}_{self.pod.ppid}"

        return self.config_entry.entry_id

    @property
    def available(self) -> bool:
        typed_coordinator: PodPointDataUpdateCoordinator = self.coordinator
        return (
            super().available
            and typed_coordinator.online is True
            and self.pod.id not in typed_coordinator.missing_pod_ids
        )

    def raise_if_pod_missing(self) -> None:
        """Never send a command to a pod which may have gone.

        Home Assistant checks availability first, but it can change while waiting.
        """
        if (
            self.coordinator.pods_unconfirmed
            or self.pod.id in self.coordinator.missing_pod_ids
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="pod_missing"
            )

    @property
    def device_info(self) -> DeviceInfo:
        name = NAME
        if len(self.psl) > 0:
            name = self.psl

        # Stay with the registered device if the serial number is unavailable
        identifier = self.coordinator.device_identifiers.get(
            self.psl, self.serial_number
        )

        # Built with the constructor, which works whether DeviceInfo is a TypedDict
        # or, from HA 2026.12, a dataclass. An unknown version is left out.
        if self.firmware_version:
            return DeviceInfo(
                identifiers={(DOMAIN, identifier)},
                name=name,
                model=self.model,
                manufacturer=NAME,
                sw_version=self.firmware_version,
            )

        return DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=name,
            model=self.model,
            manufacturer=NAME,
        )

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        """Return the state attributes."""
        return self.extra_attrs

    @property
    def charging_allowed(self) -> bool:
        """Is charging allowed by schedule?"""
        pod: Pod = self.coordinator.data[self.pod_id]
        schedules: List[Schedule] = pod.charge_schedules
        override: ChargeOverride | None = pod.charge_override

        # Pod Home chargers have schedules of their own, which smart charging ignores
        if pod.is_pod_home:
            info = compute_charging_availability(pod)
            return info.source == SOURCE_SMART_CHARGING or info.available is True

        # Are we in 'manual' mode?
        if pod.charge_mode == ChargeMode.MANUAL:
            return True

        # No schedules are found, we will assume we can charge
        if len(schedules) <= 0:
            return True

        # If there is a charge override in place, we can charge
        if override is not None and override.active:
            return True

        # A window ends as its last second begins, as it does for the schedule sensors
        now = dt_util.now()
        weekday = now.weekday() + 1

        # Is yesterday's overnight window still running?
        if self.__in_overnight_window(schedules, now):
            return True

        schedule_for_day: Schedule | None = next(
            (schedule for schedule in schedules if schedule.start_day == weekday),
            None,
        )

        # If no schedule is set for our day, return False early, there should always be a
        # schedule for each day, even if it is inactive
        if schedule_for_day is None:
            return False

        schedule_active = schedule_for_day.is_active

        # If schedule_active is None, there was a problem. we will return False
        if schedule_active is None:
            return False

        # If the schedule for this day is not active, we can charge
        if schedule_active is False:
            return True

        # An active schedule without times cannot be evaluated, we will return False
        if (
            schedule_for_day.start_time is None
            or schedule_for_day.end_time is None
            or schedule_for_day.end_day is None
        ):
            return False

        def to_int(stringy_int: str) -> int:
            return int(stringy_int)

        start_time = list(map(to_int, schedule_for_day.start_time.split(":")))
        start_date = now.replace(
            hour=start_time[0],
            minute=start_time[1],
            second=start_time[2],
            microsecond=0,
        )

        end_time = list(map(to_int, schedule_for_day.end_time.split(":")))
        end_day = schedule_for_day.end_day
        end_date = now.replace(
            hour=end_time[0], minute=end_time[1], second=end_time[2], microsecond=0
        )
        if end_day < weekday:
            # roll into next week
            # How many days do we add to the current date to get to the desired end day?
            day_offset = (7 - weekday) + end_day
            end_date = end_date + timedelta(days=day_offset)
        elif end_day > weekday:
            day_offset = end_day - weekday
            end_date = end_date + timedelta(days=day_offset)

        in_range = (
            start_date <= now < end_date and end_date - start_date > BLOCKING_WINDOW
        )

        # Are we within the range for today?
        return in_range

    @staticmethod
    def __in_overnight_window(schedules: List[Schedule], now: datetime) -> bool:
        """Is now within an active window which started yesterday and ends later?"""
        yesterday = (now.weekday() - 1) % 7 + 1
        schedule: Schedule | None = next(
            (schedule for schedule in schedules if schedule.start_day == yesterday),
            None,
        )

        if (
            schedule is None
            or not schedule.is_active
            or schedule.start_time is None
            or schedule.end_time is None
            or schedule.start_day is None
            or schedule.end_day is None
            or schedule.end_day == schedule.start_day
        ):
            return False

        hour, minute, second = map(int, schedule.end_time.split(":"))
        # The window started yesterday, so one day of its length has already passed
        days_left = (schedule.end_day - schedule.start_day) % 7 - 1
        end_date = now.replace(
            hour=hour, minute=minute, second=second, microsecond=0
        ) + timedelta(days=days_left)

        return now < end_date

    @property
    def charges_loaded(self) -> bool:
        """Has the charge history, which totals are made from, been loaded?"""
        return self.coordinator.charges_loaded

    @property
    def unit_id(self) -> int | None:
        """Return the unit id - used for schedule updates"""
        return self.pod.unit_id

    @property
    def psl(self) -> str:
        """Return the PSL - used for identifying multiple pods"""
        return self.pod.ppid or ""

    @property
    def model(self) -> str | None:
        """Return the model of our podpoint"""
        return self.pod.model.name

    @property
    def firmware_version(self) -> str | None:
        """Return the pod's firmware version"""
        firmware = None

        if self.pod.firmware and self.pod.firmware.version_info:
            firmware = self.pod.firmware.version_info.manifest_id

        return firmware

    @property
    def serial_number(self) -> str:
        """Return the serial number, or ppid"""
        if self.pod.firmware and self.pod.firmware.serial_number:
            return self.pod.firmware.serial_number

        return self.psl

    @property
    def image(self) -> str | None:
        """Return the image url for this model"""
        return self.__pod_image(self.model)

    @property
    def connected(self) -> bool:
        """Returns true if pod is connected to a vehicle"""
        # Read from the pod, as the derived state can be hidden by a pending command
        return any(
            self.compare_state(None, status.key_name)
            in (
                CHARGING_FLAG,
                ATTR_STATE_CONNECTED_WAITING,
                ATTR_STATE_SUSPENDED_EV,
                ATTR_STATE_SUSPENDED_EVSE,
            )
            for status in self.pod.statuses
        )

    @staticmethod
    def compare_state(state: str | None, pod_state: str | None) -> str | None:
        """Given two states, which one is most important"""
        ranking = ATTR_STATE_RANKING

        state_sanitized = state.lower().replace("_", "-") if state is not None else None
        pod_state_sanitized = (
            pod_state.lower().replace("_", "-") if pod_state is not None else None
        )

        # If pod state is None, but state is set, return the state
        if pod_state_sanitized is None and state_sanitized is not None:
            return state_sanitized

        if state_sanitized is None and pod_state_sanitized is not None:
            return pod_state_sanitized

        if state_sanitized is None or pod_state_sanitized is None:
            return None

        try:
            state_rank = ranking.index(state_sanitized)
        except ValueError:
            state_rank = 100

        try:
            pod_rank = ranking.index(pod_state_sanitized)
        except ValueError:
            pod_rank = 100

        winner = state_sanitized if state_rank >= pod_rank else pod_state_sanitized
        return winner

    def __pod_image(self, model: str | None) -> str | None:
        if model is None:
            return None

        model_slug = self.__model_slug(model)
        # An unfamiliar model name has no picture
        if len(model_slug) < 2:
            return None

        model_type = model_slug[0]
        model_id = model_slug[1]

        if model_type == "UP":
            model_type = "UC"

        if model_type == "1C":
            model_type = "2C"

        img = model_type

        if model_id == "03":
            img = f"{model_type}-{model_id}"

        if model_id == "05":
            img = "UC-05"

        return f"{APP_IMAGE_URL_BASE}/{img.lower()}.png"

    def __model_slug(self, model: str) -> List[str]:
        return model.upper()[3:8].split("-")

    @staticmethod
    def _td_format(td_object: timedelta) -> str:
        seconds = int(td_object.total_seconds())
        periods = [
            ("year", 60 * 60 * 24 * 365),
            ("month", 60 * 60 * 24 * 30),
            ("day", 60 * 60 * 24),
            ("hour", 60 * 60),
            ("minute", 60),
            ("second", 1),
        ]

        strings = []
        for period_name, period_seconds in periods:
            if seconds >= period_seconds:
                period_value, seconds = divmod(seconds, period_seconds)
                has_s = "s" if period_value > 1 else ""
                strings.append(f"{period_value} {period_name}{has_s}")

        output = "0s"
        if len(strings) > 0:
            output = ", ".join(strings)

        return output
