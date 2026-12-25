"""Test pod_point binary sensors."""

from typing import List, Union
from unittest.mock import Mock, call, patch

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.entity import EntityCategory
from podpointclient.connectivity_status import ConnectivityStatus, Evse
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point import async_setup_entry
from custom_components.pod_point.binary_sensor import (
    PodPointCableConnectionSensor,
    PodPointCloudConnectionSensor,
    async_setup_entry,
)
from custom_components.pod_point.const import (
    ATTR_CONNECTION_STATE_ONLINE,
    ATTR_STATE,
    DOMAIN,
)

from .const import MOCK_CONFIG
from .fixtures import CONNECTIVITY_STATUS_COMPLETE_FIXTURE
from .test_coordinator import subject_with_data as coordinator_with_data


async def setup_sensors(hass) -> List[BinarySensorEntity]:
    """Setup sensors within the test environment"""
    coordinator = await coordinator_with_data(hass)

    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    config_entry.runtime_data = coordinator

    mock = Mock()

    await async_setup_entry(hass, config_entry, mock)

    print(mock.call_args_list)
    sensors: List[
        Union(PodPointCableConnectionSensor, PodPointCloudConnectionSensor)
    ] = mock.call_args_list[0][0][0]

    return (config_entry, sensors)


@pytest.mark.asyncio
async def test_sensor_creation(hass, bypass_get_data):
    """Test that the expected number of sensors is created"""

    _, sensors = await setup_sensors(hass)

    assert 3 == len(sensors)


@pytest.mark.asyncio
async def test_cloud_connection_sensor(hass, bypass_get_data):
    """Tests for pod status sensor."""
    _, sensors = await setup_sensors(hass)

    [_, status, _] = sensors

    assert BinarySensorDeviceClass.CONNECTIVITY == status.device_class
    assert EntityCategory.DIAGNOSTIC == status.entity_category
    assert "pod_point_12234_PSL-123456_cloud_connection" == status.unique_id
    assert "cloud_connection" == status.translation_key

    status.pod.connectivity_status = ConnectivityStatus(
        CONNECTIVITY_STATUS_COMPLETE_FIXTURE
    )
    assert status.is_on is True

    status.pod.connectivity_status.evses[0].connectivity_state.connectivity_status = (
        "FOO"
    )
    assert status.is_on is False

    # Nothing is known, which is not the same as being offline
    status.pod.connectivity_status = None
    assert status.is_on is None


@pytest.mark.asyncio
async def test_cable_connection_sensor(hass, bypass_get_data):
    """Tests for pod status sensor."""
    _, sensors = await setup_sensors(hass)

    [status, _, _] = sensors

    assert BinarySensorDeviceClass.PLUG == status.device_class
    assert "pod_point_12234_PSL-123456_cable_status" == status.unique_id
    assert "cable_status" == status.translation_key

    [door] = status.pod.statuses
    for key_name, plugged_in in (
        ("charging", True),
        ("CHARGING", True),
        ("suspended-ev", True),
        ("SUSPENDED_EV", True),
        ("suspended-evse", True),
        ("SUSPENDED_EVSE", True),
        ("connected-waiting-for-schedule", True),
        ("available", False),
        ("out-of-service", False),
        (None, False),
        ("foo", False),
    ):
        door.key_name = key_name
        assert status.is_on is plugged_in, key_name

    # Neither a pending command nor a schedule changes whether it is plugged in
    door.key_name = "charging"
    for state in ("pending", "connected-waiting-for-schedule", "available"):
        status.extra_attrs[ATTR_STATE] = state
        assert status.is_on is True

    status.pod.statuses = []
    assert status.is_on is False


@pytest.mark.asyncio
async def test_cable_connection_sensor_availability(hass, bypass_get_data):
    """The cable sensor is unavailable only while the pod reports it is not online"""
    _, sensors = await setup_sensors(hass)
    [status, _, _] = sensors
    status.coordinator.last_update_success = True

    status.pod.connectivity_status = ConnectivityStatus(
        CONNECTIVITY_STATUS_COMPLETE_FIXTURE
    )
    state = status.pod.connectivity_status.evses[0].connectivity_state
    state.connectivity_status = "ONLINE"
    assert status.available is True

    state.connectivity_status = "OFFLINE"
    assert status.available is False

    state.connectivity_status = None
    assert status.available is True

    status.pod.connectivity_status = None
    assert status.available is True

    status.coordinator.online = False
    assert status.available is False
