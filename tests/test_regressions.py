"""Regression tests for coordinator, service and entity edge cases."""

from unittest.mock import AsyncMock, MagicMock, Mock, patch

from homeassistant.helpers.update_coordinator import UpdateFailed
from podpointclient.factories import ChargeFactory, PodFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pod_point.const import DOMAIN
from custom_components.pod_point.services import (
    PodPointServiceException,
    handle_charge_now,
    handle_stop_charge_now,
)
from custom_components.pod_point.sensor import PodPointSignalStrengthSensor
from custom_components.pod_point.update import UPDATE_ENTITY_TYPES, PodUpdateEntity

from .const import MOCK_CONFIG
from .fixtures import CHARGES_COMPLETE_FIXTURE, POD_COMPLETE_FIXTURE
from .test_coordinator import subject, subject_with_data


@pytest.mark.parametrize("handler", [handle_charge_now, handle_stop_charge_now])
async def test_services_reject_multiple_pods(hass, handler):
    """Services explain that only single pod accounts are supported"""
    coordinator = Mock(pods=[Mock(), Mock()])

    with pytest.raises(PodPointServiceException):
        await handler(hass, coordinator, Mock(data={"hours": 1}))


async def test_charges_fetched_when_none_known(hass, bypass_get_data):
    """A pod with no charge history still picks up its first charge"""
    coordinator = await subject(hass)
    with patch(
        "podpointclient.client.PodPointClient.async_get_all_charges",
        return_value=[],
    ):
        await coordinator.async_refresh()

    await coordinator.async_refresh()

    assert len(coordinator.data[0].charges) == 9


async def test_removed_charge_falls_back_to_full_history(hass, bypass_get_data):
    """A known charge disappearing does not fail every refresh"""
    coordinator = await subject(hass)
    await coordinator.async_refresh()
    remaining = ChargeFactory().build_charges(CHARGES_COMPLETE_FIXTURE)[1:]

    # Fresh pods, as the real API returns, so charges do not accumulate on them
    coordinator.api.async_get_all_pods = AsyncMock(
        return_value=PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE]})
    )
    with patch(
        "podpointclient.client.PodPointClient.async_get_charges",
        side_effect=[remaining, []],
    ), patch(
        "podpointclient.client.PodPointClient.async_get_all_charges",
        return_value=remaining,
    ):
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert len(coordinator.data[0].charges) == 8


@pytest.mark.parametrize("count,reloads", [(2, 1), (0, 0)])
async def test_changed_pods(hass, bypass_get_data, count, reloads):
    """A changed set of pods keeps the old data and reloads if there are pods"""
    coordinator = await subject_with_data(hass)
    coordinator.config_entry = Mock(entry_id="test")
    old_pods = coordinator.data
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1}
    new_pods = PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE, other][:count]})
    coordinator.api.async_get_all_pods = AsyncMock(return_value=new_pods)

    with patch.object(
        hass.config_entries, "async_schedule_reload", MagicMock()
    ) as reload, pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    assert reload.call_count == reloads
    assert coordinator.pods is old_pods


async def test_unavailable_after_failed_update(hass, bypass_get_data):
    """Entities are unavailable after any failed update"""
    coordinator = await subject_with_data(hass)
    entity = PodPointSignalStrengthSensor(coordinator, Mock(), 0)
    coordinator.last_update_success = False

    assert entity.available is False


async def test_signal_strength_without_evses(hass, bypass_get_data):
    """An empty evses list does not break the sensor"""
    coordinator = await subject_with_data(hass)
    coordinator.data[0].connectivity_status = Mock(evses=[])

    assert PodPointSignalStrengthSensor(coordinator, Mock(), 0).native_value == 0


async def test_update_entity_without_firmware(hass, bypass_get_data):
    """Missing firmware is reported as unknown"""
    coordinator = await subject_with_data(hass)
    entity = PodUpdateEntity(coordinator, UPDATE_ENTITY_TYPES, Mock(), 0)
    coordinator.data[0].firmware = None

    assert entity.installed_version is None
    assert entity.latest_version is None
    assert entity.release_notes() is None


async def test_added_pod_reloads_entry(hass, bypass_get_data):
    """Adding a pod reloads the entry, creating entities for it"""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    old_coordinator = hass.data[DOMAIN][entry.entry_id]

    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    with patch(
        "podpointclient.client.PodPointClient.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE, other]}
        ),
    ):
        await old_coordinator.async_refresh()
        await hass.async_block_till_done()

    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator is not old_coordinator
    assert len(coordinator.data) == 2
    assert hass.states.get("switch.psl_2_charging_allowed") is not None
