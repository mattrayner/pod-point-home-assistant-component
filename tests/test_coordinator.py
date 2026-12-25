"""Test pod_point setup process."""

# from unittest import mock
import copy
from datetime import timedelta
from email.headerregistry import ContentTransferEncodingHeader
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from podpointclient.client import PodPointClient
from podpointclient.errors import ApiConnectionError, AuthError, SessionError
from podpointclient.factories import (
    ChargeFactory,
    FirmwareFactory,
    PodFactory,
    UserFactory,
)
from podpointclient.pod import Pod
from podpointclient.user import User
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point import async_setup_entry
from custom_components.pod_point.const import DOMAIN
from custom_components.pod_point.coordinator import (
    PodPointDataUpdateCoordinator,
    UpdateFailed,
)

from .const import MOCK_CONFIG
from .fixtures import (
    CHARGES_COMPLETE_FIXTURE,
    FIRMWARE_COMPLETE_FIXTURE,
    POD_COMPLETE_FIXTURE,
    USER_COMPLETE_FIXTURE,
)


async def subject(hass) -> PodPointDataUpdateCoordinator:
    """Rerturn a setup coordinator"""
    session = async_get_clientsession(hass)
    client = PodPointClient(
        username="test@example.com", password="password", session=session
    )

    # Setup our data coordinator with the desired scan interval
    return PodPointDataUpdateCoordinator(
        hass, client=client, scan_interval=timedelta(seconds=3000)
    )


async def subject_with_data(hass) -> PodPointDataUpdateCoordinator:
    """Return a setup coodrinator with pods"""
    pod_factory = PodFactory()
    pods = pod_factory.build_pods({"pods": [POD_COMPLETE_FIXTURE]})
    firmware_factory = FirmwareFactory()
    pods[0].firmware = firmware_factory.build_firmwares(FIRMWARE_COMPLETE_FIXTURE)[0]
    user_factory = UserFactory()
    user = user_factory.build_user(USER_COMPLETE_FIXTURE)

    coordinator: PodPointDataUpdateCoordinator = await subject(hass)
    coordinator.pods = pods
    coordinator.data = pods
    coordinator.user = user
    coordinator.online = True
    coordinator.charges_loaded = True
    return coordinator


async def subject_with_data_offline(hass) -> PodPointDataUpdateCoordinator:
    """Return an offline marked coordinator"""
    coordinator: PodPointDataUpdateCoordinator = await subject_with_data(hass)
    coordinator.online = False

    return coordinator


# Test that refreshes work as expected and populate pods
@pytest.mark.asyncio
async def test_coordinator_refresh(hass, bypass_get_data):
    """Test entry setup and unload."""
    coordinator: PodPointDataUpdateCoordinator = await subject(hass)
    assert coordinator.online is None

    coordinator.online = False

    await coordinator.async_refresh()

    assert len(coordinator.data) == 1
    assert coordinator.online is True

    pod = coordinator.data[0]
    assert isinstance(pod, Pod)
    assert len(pod.charges) == 9
    assert pod.last_charge_cost == 116
    assert isinstance(coordinator.user, User) is True


# Test refreshes with connection errors fail as expected
@pytest.mark.asyncio
async def test_coordinator_refresh_connection_error(hass, error_on_get_data):
    """Test entry setup and unload."""
    # coordinator: PodPointDataUpdateCoordinator = await subject_with_data(hass)

    session = async_get_clientsession(hass)
    client = PodPointClient(
        username="test@example.com", password="password", session=session
    )

    client.async_get_all_pods = AsyncMock(
        side_effect=ApiConnectionError("CONNECTION_ERROR_MESSAGE")
    )

    # Setup our data coordinator with the desired scan interval
    coordinator = PodPointDataUpdateCoordinator(
        hass, client=client, scan_interval=timedelta(seconds=300)
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    assert coordinator.online is False


# Test refreshes with auth an session errrors fail as expected
@pytest.mark.asyncio
async def test_coordinator_refresh_auth_session_error(hass, error_on_get_data):
    """Test entry setup and unload."""
    # coordinator: PodPointDataUpdateCoordinator = await subject_with_data(hass)

    session = async_get_clientsession(hass)
    client = PodPointClient(
        username="test@example.com", password="password", session=session
    )

    client.async_get_all_pods = AsyncMock(
        side_effect=AuthError(401, "AUTH_ERROR_MESSAGE")
    )

    # Setup our data coordinator with the desired scan interval
    coordinator = PodPointDataUpdateCoordinator(
        hass, client=client, scan_interval=timedelta(seconds=300)
    )

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()

    client.async_get_all_pods = AsyncMock(
        side_effect=SessionError(401, "AUTH_ERROR_MESSAGE")
    )

    # Setup our data coordinator with the desired scan interval
    coordinator = PodPointDataUpdateCoordinator(
        hass, client=client, scan_interval=timedelta(seconds=300)
    )

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


# Test refreshes with an exception fail as expected
@pytest.mark.asyncio
async def test_coordinator_refresh_unexpected_exception(hass, error_on_get_data):
    """Test entry setup and unload."""
    # coordinator: PodPointDataUpdateCoordinator = await subject_with_data(hass)

    session = async_get_clientsession(hass)
    client = PodPointClient(
        username="test@example.com", password="password", session=session
    )

    client.async_get_all_pods = AsyncMock(
        side_effect=KeyError("CONNECTION_ERROR_MESSAGE")
    )

    # Setup our data coordinator with the desired scan interval
    coordinator = PodPointDataUpdateCoordinator(
        hass, client=client, scan_interval=timedelta(seconds=300)
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


# TODO: Add a test for repair flow creation and cleanup


# Pod Point can return a charge schedule with no status. podpointclient 1.7.0 treats
# that as inactive, for both the account's pods and the user's own nested pod.
def test_null_schedule_status_is_inactive():
    """A null status does not crash pod or user serialisation."""
    schedule = {**POD_COMPLETE_FIXTURE["charge_schedules"][0], "status": None}
    pod_data = {**POD_COMPLETE_FIXTURE, "charge_schedules": [schedule]}

    pod = PodFactory().build_pods({"pods": [pod_data]})[0]
    user = UserFactory().build_user(
        {"users": {**USER_COMPLETE_FIXTURE["users"], "unit": {"pod": pod_data}}}
    )

    for each in (pod, user.unit.pod):
        assert each.charge_schedules[0].is_active is False
    assert pod.dict["charge_schedules"][0]["status"] == {"is_active": False}
    assert user.dict["unit"]["pod"]["charge_schedules"][0]["status"] == {
        "is_active": False
    }


@pytest.mark.asyncio
async def test_last_charge_cost_prefers_newest_even_when_none(hass, bypass_get_data):
    """A newer completed charge with energy_cost=None wins over an older costed charge."""
    coordinator = await subject(hass)
    older_data = copy.deepcopy(CHARGES_COMPLETE_FIXTURE["charges"][1])
    older_data["id"] = 1
    older_data["starts_at"] = "2022-02-01T10:00:00+00:00"
    older_data["ends_at"] = "2022-02-01T11:00:00+00:00"
    older_data["energy_cost"] = 150

    newer_data = copy.deepcopy(CHARGES_COMPLETE_FIXTURE["charges"][1])
    newer_data["id"] = 2
    newer_data["starts_at"] = "2022-02-02T10:00:00+00:00"
    newer_data["ends_at"] = "2022-02-02T11:00:00+00:00"
    newer_data["energy_cost"] = None

    charges = ChargeFactory().build_charges({"charges": [older_data, newer_data]})
    coordinator.api.async_get_all_charges = AsyncMock(return_value=charges)

    await coordinator.async_refresh()

    assert coordinator.data[0].last_charge_cost is None


@pytest.mark.asyncio
async def test_boundary_timer_not_armed_when_last_update_failed(hass, bypass_get_data):
    """async_update_listeners does not arm a boundary timer after a failed update."""
    coordinator = await subject_with_data(hass)
    coordinator.data[0].charge_schedules[0].status.is_active = True
    coordinator.last_update_success = False

    with patch(
        "custom_components.pod_point.coordinator.async_track_point_in_utc_time"
    ) as track:
        coordinator.async_update_listeners()
        track.assert_not_called()

        coordinator.last_update_success = True
        coordinator.async_update_listeners()
        track.assert_called_once()

    await coordinator.async_shutdown()


@pytest.mark.asyncio
async def test_repair_issue_skipped_when_ppid_is_none(hass, bypass_get_data):
    """A pod without a ppid does not create a firmware_update_None issue."""
    coordinator = await subject_with_data(hass)
    pod = coordinator.data[0]
    pod.ppid = None
    firmware = Mock(update_available=True)
    process = "_PodPointDataUpdateCoordinator__process_repair_notification"

    getattr(coordinator, process)(hass, firmware, pod)

    assert not ir.async_get(hass).issues
