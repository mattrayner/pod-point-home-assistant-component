"""Select platform for pod_point."""

from datetime import datetime, timezone
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from podpointclient.client import PodPointClient

from .const import DOMAIN
from .coordinator import PodPointConfigEntry, PodPointDataUpdateCoordinator
from .entity import PodPointEntity

_LOGGER: logging.Logger = logging.getLogger(__package__)

PARALLEL_UPDATES = 1

OPTION_SCHEDULED = "scheduled"
OPTION_ALWAYS_ON = "always_on"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PodPointConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up select platform."""
    coordinator: PodPointDataUpdateCoordinator = entry.runtime_data
    if coordinator.online is False:
        return

    selects: list[SelectEntity] = []
    for index, pod in enumerate(coordinator.data):
        if pod.is_pod_home:
            selects.append(PodPointBasicChargeModeSelect(coordinator, entry, index))

    if selects:
        async_add_devices(selects)


class PodPointBasicChargeModeSelect(PodPointEntity, SelectEntity):
    """Select entity for Pod Home basic charge mode (Scheduled vs Always On)."""

    _attr_has_entity_name = True
    _attr_translation_key = "basic_charge_mode"
    _attr_options = [OPTION_SCHEDULED, OPTION_ALWAYS_ON]

    @property
    def unique_id(self) -> str:
        return f"{super().unique_id}_basic_charge_mode"

    @property
    def available(self) -> bool:
        return super().available and self.pod.smart_charging_status == "INACTIVE"

    @property
    def current_option(self) -> str:
        override = self.pod.charge_override
        if (
            override is not None
            and override.ends_at is None
            and override.requested_at is not None
        ):
            return OPTION_ALWAYS_ON
        return OPTION_SCHEDULED

    async def async_select_option(self, option: str) -> None:
        """Switch Pod Home basic charge mode between Scheduled and Always On."""
        # Actions do not check that an entity is available
        if self.coordinator.pods_unconfirmed or not super().available:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="pod_missing"
            )
        if self.pod.smart_charging_status != "INACTIVE":
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="smart_charging_on"
            )

        api: PodPointClient = self.coordinator.api
        if option == OPTION_ALWAYS_ON:
            accepted = await self.coordinator.async_send_command(
                api.async_set_basic_charge_mode_always_on(self.pod)
            )
        elif option == OPTION_SCHEDULED:
            accepted = await self.coordinator.async_send_command(
                api.async_set_basic_charge_mode_scheduled(self.pod)
            )
        else:
            raise ValueError(f"Unsupported basic charge mode option: {option}")

        # Refresh even if unconfirmed, as the change may still have been made
        self.coordinator.last_message_at = datetime.now(timezone.utc)
        await self.coordinator.async_request_refresh()

        if not accepted:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="charge_mode_rejected",
            )
