"""Switch platform for pod_point."""

from datetime import datetime, timezone
import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from podpointclient.charge_mode import ChargeMode
from podpointclient.client import PodPointClient

from .const import DOMAIN
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .entity import PodPointEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

# Send one command at a time to Pod Point
PARALLEL_UPDATES = 1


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

    switches: list[SwitchEntity] = []

    for i, pod in enumerate(coordinator.data):
        if not pod.is_pod_home:
            switches.append(PodPointChargingAllowedSwitch(coordinator, entry, i))
        switches.append(PodPointChargeModeSwitch(coordinator, entry, i))
    async_add_devices(switches)


class PodPointChargingAllowedSwitch(PodPointEntity, SwitchEntity):
    """pod_point switch class."""

    _attr_has_entity_name = True
    _attr_translation_key = "charging_allowed"

    async def async_turn_on(
        self, **kwargs: Any
    ) -> None:  # pylint: disable=unused-argument
        """Allow charging (clear schedule)"""
        api: PodPointClient = self.coordinator.api
        if not await self.coordinator.async_send_command(
            api.async_set_schedule(enabled=False, pod=self.pod)
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="schedule_rejected"
            )

        self.coordinator.last_message_at = datetime.now(timezone.utc)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(
        self, **kwargs: Any
    ) -> None:  # pylint: disable=unused-argument
        """Block charging (turn on schedule). Unless an override or charge mode would prevent this functionality"""
        api: PodPointClient = self.coordinator.api

        # Exit early if the pod cannot be switched off due to charge mode or override
        if self._override_to_on():
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="charging_override_active"
            )

        if not await self.coordinator.async_send_command(
            api.async_set_schedule(enabled=True, pod=self.pod)
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="schedule_rejected"
            )

        self.coordinator.last_message_at = datetime.now(timezone.utc)
        await self.coordinator.async_request_refresh()

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_charging_allowed"

    @property
    def is_on(self) -> bool:
        """Return true if the switch is on."""
        return self.charging_allowed

    @property
    def available(self) -> bool:
        if self._override_to_on():
            return False

        return super().available

    def _override_to_on(self) -> bool:
        return self.pod.charge_mode == ChargeMode.MANUAL or (
            self.pod.charge_override is not None and self.pod.charge_override.active
        )


class PodPointChargeModeSwitch(PodPointEntity, SwitchEntity):
    """pod_point switch class."""

    _attr_translation_key = "smart_charge_mode"
    _attr_has_entity_name = True

    async def __async_after_charge_mode_change(self, accepted: bool) -> None:
        # Refresh even if unconfirmed, as the change may still have been made
        self.coordinator.last_message_at = datetime.now(timezone.utc)
        await self.coordinator.async_request_refresh()

        if not accepted:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="charge_mode_rejected"
            )

    async def async_turn_on(
        self, **kwargs: Any
    ) -> None:  # pylint: disable=unused-argument
        """Set charge mode to smart"""
        api: PodPointClient = self.coordinator.api
        accepted = await self.coordinator.async_send_command(
            api.async_set_charge_mode_smart(self.pod)
        )
        await self.__async_after_charge_mode_change(accepted)

    async def async_turn_off(
        self, **kwargs: Any
    ) -> None:  # pylint: disable=unused-argument
        """Set charge mode to manual"""
        api: PodPointClient = self.coordinator.api
        accepted = await self.coordinator.async_send_command(
            api.async_set_charge_mode_manual(self.pod)
        )
        await self.__async_after_charge_mode_change(accepted)

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_smart_charge_mode"

    @property
    def is_on(self) -> bool | None:
        if self.pod.is_pod_home:
            # Unknown if Pod Point send a status we do not recognise
            return {"ACTIVE": True, "INACTIVE": False}.get(
                self.pod.smart_charging_status or ""
            )
        return (
            self.pod.charge_mode == ChargeMode.SMART
            or self.pod.charge_mode == ChargeMode.OVERRIDE
        )
