"""Diagnostics support for Pod Point."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from podpointclient.charge import Charge
from podpointclient.connectivity_status import ConnectivityStatus, Evse
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule

from .const import CONF_EMAIL, CONF_PASSWORD, CONF_REFRESH_TOKEN
from .coordinator import PodPointConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, CONF_REFRESH_TOKEN}


def _schedule_diagnostics(schedules: list[Schedule]) -> list[dict[str, Any]]:
    """Describe schedules without their identifiers."""
    return [
        {
            "start_day": schedule.start_day,
            "start_time": schedule.start_time,
            "end_day": schedule.end_day,
            "end_time": schedule.end_time,
            "is_active": schedule.is_active,
        }
        for schedule in schedules
    ]


def _charge_diagnostics(charge: Charge, pods: list[Pod]) -> dict[str, Any]:
    """Describe a charge, without ids or its address, to explain missing energy."""
    location: Charge.Location | None = charge.location
    return {
        "starts_at": charge.starts_at,
        "ends_at": charge.ends_at,
        "kwh_used": charge.kwh_used,
        "duration": charge.duration,
        "has_cost": charge.energy_cost is not None,
        # None and False are kept apart, as only True counts as a home charge
        "home": location.home if location else None,
        "location_timezone": location.timezone if location else None,
        "matches_a_pod": charge.pod.id is not None
        and charge.pod.id in {pod.unit_id for pod in pods if pod.unit_id is not None},
    }


def _energy_offer_diagnostics(
    status: ConnectivityStatus | None,
) -> dict[str, Any] | None:
    """Describe the charger's energy offer from the first EVSE, if any."""
    evse = status.evses[0] if status and status.evses else None
    offer: Evse.EnergyOfferStatus | None = evse.energy_offer_status if evse else None
    if offer is None or (
        offer.is_offering_energy is None
        and offer.reason is None
        and offer.until is None
    ):
        return None
    return {
        "offering_energy": offer.is_offering_energy,
        "reason": offer.reason,
        "until": offer.until.isoformat() if offer.until else None,
    }


def _pod_diagnostics(pod: Pod) -> dict[str, Any]:
    """Pick the fields which help with debugging.

    Pod data holds the home's location and serial numbers, so fields are chosen
    one by one rather than redacted from the whole.
    """
    status = pod.connectivity_status
    override = pod.charge_override

    return {
        "model": pod.model.name,
        "firmware_version": pod.firmware.firmware_version if pod.firmware else None,
        "update_available": pod.firmware.update_available if pod.firmware else None,
        "statuses": [item.key_name for item in pod.statuses],
        "connectivity_status": status.connectivity_status if status else None,
        "energy_offer": _energy_offer_diagnostics(status),
        "charging_state": pod.charging_state,
        "charge_mode": pod.charge_mode,
        "charge_override_ends_at": override.ends_at if override else None,
        "smart_charging_status": pod.smart_charging_status,
        "timezone": pod.timezone,
        "charge_schedules": _schedule_diagnostics(pod.charge_schedules),
        "manual_schedules": _schedule_diagnostics(pod.manual_schedules),
        "last_message_at": pod.last_message_at,
        "charge_count": len(pod.charges),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PodPointConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    diagnostics: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(entry.data, TO_REDACT),
            "options": dict(entry.options),
        },
    }

    # Not set while setup is failing, which is when diagnostics are most wanted
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return diagnostics

    pods = coordinator.data or []
    return {
        **diagnostics,
        "last_update_success": coordinator.last_update_success,
        "update_interval": (
            coordinator.update_interval.total_seconds()
            if coordinator.update_interval
            else None
        ),
        "charges": coordinator.charge_counts,
        "recent_charges": [
            _charge_diagnostics(charge, pods) for charge in coordinator.recent_charges
        ],
        "pods": [_pod_diagnostics(pod) for pod in pods],
    }
