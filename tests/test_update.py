"""Test pod_point sensors."""

import asyncio
from datetime import datetime
from typing import List, Union
from unittest.mock import Mock, call, patch

import aiohttp
from homeassistant.components import switch
from homeassistant.components.sensor import (
    SensorStateClass,
    SensorDeviceClass,
)
from homeassistant.components.switch import SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.const import (
    ATTR_ENTITY_ID,
    UnitOfEnergy,
)
import homeassistant.helpers.aiohttp_client as client
from podpointclient.pod import Pod
import pytest
from .ha import MockConfigEntry

# from custom_components.pod_point import async_setup_entry
from custom_components.pod_point.const import (
    ATTR_STATE,
    ATTR_STATE_AVAILABLE,
    ATTR_STATE_CHARGING,
    ATTR_STATE_CONNECTED_WAITING,
    ATTR_STATE_OUT_OF_SERVICE,
    ATTR_STATE_UNAVAILABLE,
    ATTR_STATE_WAITING,
    DEFAULT_NAME,
    DOMAIN,
    SENSOR,
    SWITCH,
)
from custom_components.pod_point.update import PodUpdateEntity, async_setup_entry

from .const import MOCK_CONFIG
from .fixtures import POD_COMPLETE_FIXTURE
from .test_coordinator import subject_with_data as coordinator_with_data


async def setup_updates(hass) -> List[PodUpdateEntity]:
    """Setup updates within the test environment"""
    coordinator = await coordinator_with_data(hass)

    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    config_entry.runtime_data = coordinator

    mock = Mock()

    await async_setup_entry(hass, config_entry, mock)

    print(mock.call_args_list)
    updates: List[PodUpdateEntity] = mock.call_args_list[0][0][0]

    return (config_entry, updates)


@pytest.mark.asyncio
async def test_update_sensor(hass, bypass_get_data):
    """Tests for pod updates sensor."""
    _, updates = await setup_updates(hass)

    [update] = updates

    assert "pod_point_12234_PSL-123456_update" == update.unique_id

    assert "A30P-3.1.22-00001" == update.installed_version
    assert "A30P-3.1.22-00001" == update.latest_version
    assert update.release_summary is None
    assert "PSL-123456 is up to date!" == update.release_notes()

    update.pod.firmware.update_status.is_update_available = True
    assert "A30P-3.1.22-00001_UPDATE_AVAILABLE" == update.latest_version
    assert "A new firmware release is available." == update.release_summary
    assert (
        "A firmware update is available for PSL-123456.\n\nExternal updating is not supported by the Pod Point APIs, please check the Pod Point mobile app for next steps."
        == update.release_notes()
    )


@pytest.mark.asyncio
async def test_update_handles_missing_version_and_ppid(hass, bypass_get_data):
    """Missing firmware_version suppresses has_update; missing ppid falls back cleanly."""
    _, updates = await setup_updates(hass)
    [update] = updates

    update.pod.firmware.version_info.manifest_id = None
    update.pod.firmware.update_status.is_update_available = True
    assert update.installed_version is None
    assert update.latest_version is None
    assert update.has_update is False
    assert update.release_summary is None

    update.pod.ppid = None
    notes = update.release_notes()
    assert "A firmware update is available for your pod." in notes
    assert "for None" not in notes

    update.pod.firmware.update_status.is_update_available = False
    assert "your pod is up to date!" == update.release_notes()
