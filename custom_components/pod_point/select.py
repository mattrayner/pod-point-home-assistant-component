"""Select platform for pod_point."""

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from podpointclient.client import PodPointClient

from .const import DOMAIN, SMART_CHARGING_INACTIVE
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .entity import PodPointEntity
from .schedule import blocking_schedules, is_schedule_blocked

_LOGGER: logging.Logger = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

OPTION_SCHEDULED = "scheduled"
OPTION_ALWAYS_ON = "always_on"
OPTION_OFF = "off"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PodPointConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up select platform."""
    coordinator: PodPointDataUpdateCoordinator = entry.runtime_data
    selects: list[SelectEntity] = []
    for index, pod in enumerate(coordinator.data):
        if pod.is_pod_home:
            selects.append(PodPointBasicChargeModeSelect(coordinator, entry, index))

    if selects:
        async_add_devices(selects)


class PodPointBasicChargeModeSelect(PodPointEntity, SelectEntity):
    """Select entity for Pod Home basic charge mode (Scheduled, Always On, or Off)."""

    _attr_has_entity_name = True
    _attr_translation_key = "basic_charge_mode"
    _attr_options = [OPTION_SCHEDULED, OPTION_ALWAYS_ON, OPTION_OFF]  # noqa: RUF012

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_basic_charge_mode"

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.pod.smart_charging_status == SMART_CHARGING_INACTIVE
        )

    @property
    def current_option(self) -> str:
        override = self.pod.charge_override
        if (
            override is not None
            and override.ends_at is None
            and override.requested_at is not None
        ):
            return OPTION_ALWAYS_ON
        if is_schedule_blocked(self.pod.manual_schedules):
            return OPTION_OFF
        return OPTION_SCHEDULED

    async def _async_restore_schedule_if_needed(self) -> bool:
        """Restore the previously saved schedule if it is still blocked."""
        saved = await self.coordinator.async_get_saved_schedules(self.pod)
        if saved is None:
            return False
        if not is_schedule_blocked(self.pod.manual_schedules):
            await self.coordinator.async_clear_saved_schedules(self.pod)
            return False

        accepted = await self.coordinator.async_send_command(
            self.coordinator.api.async_set_schedules(self.pod, saved)
        )
        if not accepted:
            await self.coordinator.async_finish_command(
                self.pod, False, "schedule_rejected", refresh_schedules=True
            )

        await self.coordinator.async_clear_saved_schedules(self.pod)
        return True

    async def async_select_option(self, option: str) -> None:
        """Switch Pod Home basic charge mode between Scheduled, Always On, and Off."""
        self.raise_if_pod_missing()
        if self.pod.smart_charging_status != SMART_CHARGING_INACTIVE:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="smart_charging_on"
            )

        api: PodPointClient = self.coordinator.api
        if option == OPTION_OFF:
            if self.pod.manual_schedules and not is_schedule_blocked(
                self.pod.manual_schedules
            ):
                await self.coordinator.async_save_schedules(
                    self.pod, self.pod.manual_schedules
                )
            if self.pod.charge_override is not None:
                accepted = await self.coordinator.async_send_command(
                    api.async_set_basic_charge_mode_scheduled(self.pod)
                )
                if not accepted:
                    await self.coordinator.async_finish_command(
                        self.pod, False, "charge_mode_rejected"
                    )
            accepted = await self.coordinator.async_send_command(
                api.async_set_schedules(self.pod, blocking_schedules())
            )
            await self.coordinator.async_finish_command(
                self.pod, accepted, "schedule_rejected", refresh_schedules=True
            )
            return

        if option == OPTION_SCHEDULED:
            restored = await self._async_restore_schedule_if_needed()
            if not restored or self.pod.charge_override is not None:
                accepted = await self.coordinator.async_send_command(
                    api.async_set_basic_charge_mode_scheduled(self.pod)
                )
                await self.coordinator.async_finish_command(
                    self.pod,
                    accepted,
                    "charge_mode_rejected",
                    refresh_schedules=restored,
                )
            else:
                await self.coordinator.async_finish_command(
                    self.pod, True, "schedule_rejected", refresh_schedules=True
                )
            return

        if option == OPTION_ALWAYS_ON:
            restored = await self._async_restore_schedule_if_needed()
            accepted = await self.coordinator.async_send_command(
                api.async_set_basic_charge_mode_always_on(self.pod)
            )
            await self.coordinator.async_finish_command(
                self.pod,
                accepted,
                "charge_mode_rejected",
                refresh_schedules=restored,
            )
            return

        raise ValueError(f"Unsupported basic charge mode option: {option}")
