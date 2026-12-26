"""Test pod_point switch."""

# import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import encode_rfc2231
from typing import List
from unittest.mock import Mock, call, patch

# import aiohttp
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
from homeassistant.helpers.device_registry import DeviceInfo
from podpointclient.charge_mode import ChargeMode
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule, ScheduleStatus
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point import async_setup_entry
from custom_components.pod_point.const import (
    ATTR_STATE,
    ATTR_STATE_AVAILABLE,
    ATTR_STATE_OUT_OF_SERVICE,
    ATTR_STATE_UNAVAILABLE,
    DEFAULT_NAME,
    DOMAIN,
    SENSOR,
    SWITCH,
)
from custom_components.pod_point.entity import PodPointEntity
from custom_components.pod_point.schedule import compute_charging_availability
from custom_components.pod_point.sensor import (
    PodPointSensor,
    PodPointTotalEnergySensor,
    async_setup_entry,
)

from .const import MOCK_CONFIG
from .fixtures import POD_COMPLETE_FIXTURE
from .test_coordinator import subject_with_data as coordinator_with_data


async def setup_entity(hass) -> Pod:
    """Setup sensors within the test environment"""
    coordinator = await coordinator_with_data(hass)

    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    return PodPointEntity(coordinator, config_entry, 0)


@pytest.mark.asyncio
async def test_pod_point_entity(hass, bypass_get_data):
    """Test attributes of a PodPointEntity"""
    entity: PodPointEntity = await setup_entity(hass)

    assert 0 == entity.pod_id

    assert Pod == type(entity.pod)
    assert "pod_point_12234_PSL-123456" == entity.unique_id
    assert True is entity.available

    entity.coordinator.online = False
    assert False is entity.available

    entity.coordinator.online = True

    assert (
        DeviceInfo(
            identifiers={("pod_point", "123456789")},
            manufacturer="Pod Point",
            model="S7-UC-03-ACA",
            name="PSL-123456",
            sw_version="A30P-3.1.22-00001",
        )
        == entity.device_info
    )

    assert {
        "attribution": "Data provided by https://pod-point.com/",
        "charge_schedules": [
            {
                "end_day": 2,
                "end_time": "00:00:00",
                "start_day": 1,
                "start_time": "06:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 2,
                "end_time": "07:00:00",
                "start_day": 2,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 3,
                "end_time": "07:00:00",
                "start_day": 3,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 4,
                "end_time": "07:00:00",
                "start_day": 4,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 5,
                "end_time": "07:00:00",
                "start_day": 5,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 6,
                "end_time": "07:00:00",
                "start_day": 6,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
            {
                "end_day": 7,
                "end_time": "07:00:00",
                "start_day": 7,
                "start_time": "02:00:00",
                "status": {"is_active": False},
            },
        ],
        "commissioned_at": "2022-01-25T09:00:00+00:00",
        "contactless_enabled": False,
        "created_at": "2022-02-13T10:39:05+00:00",
        "current_kwh": 0.0,
        "evZone": False,
        "home": True,
        "id": 12234,
        "integration": "pod_point",
        "last_contact_at": "2022-02-15T11:18:56+00:00",
        "model": {
            "id": 123,
            "image_url": None,
            "name": "S7-UC-03-ACA",
            "supports_contactless": False,
            "supports_ocpp": False,
            "supports_payg": False,
            "vendor": "Pod Point",
        },
        "payg": False,
        "ppid": "PSL-123456",
        "price": None,
        "public": False,
        "state": "charging",
        "statuses": [
            {
                "door": "A",
                "door_id": 1,
                "id": 2,
                "key_name": "charging",
                "label": "Charging",
                "name": "Charging",
            }
        ],
        "suggested_area": "Outside",
        "timezone": "UTC",
        "total_kwh": 0.0,
        "total_charge_seconds": 0,
        "unit_connectors": [
            {
                "connector": {
                    "charge_method": "Single Phase AC",
                    "current": 32,
                    "door": "A",
                    "door_id": 1,
                    "has_cable": False,
                    "id": 123,
                    "power": 7,
                    "socket": {
                        "description": "Type 2 socket",
                        "ocpp_code": 3,
                        "ocpp_name": "sType2",
                        "type": "IEC 62196-2 Type 2",
                    },
                    "voltage": 230,
                }
            }
        ],
        "unit_id": 123456,
        "total_cost": 0,
        "firmware": {
            "update_status": {"is_update_available": False},
            "version_info": {"manifest_id": "A30P-3.1.22-00001"},
        },
        "charge_mode": ChargeMode.SMART,
        "charge_override": None,
        "charging_state": "Unknown",
        "connectivity_status": None,
        "last_message_at": None,
        "offering_energy": False,
    } == entity.extra_state_attributes

    # The owner's name and description for the pod are personal data
    entity.pod.name = "Jane's charger"
    entity.pod.description = "1 Example Street"
    entity._PodPointEntity__update_attrs()
    assert "name" not in entity.extra_state_attributes
    assert "description" not in entity.extra_state_attributes

    assert True is entity.charging_allowed

    # With no schedules
    entity.pod.timezone = "Etc/UTC"
    schedules = entity.pod.charge_schedules
    entity.pod.charge_schedules = []
    assert True is entity.charging_allowed

    # With no schedule for the current day
    entity.pod.charge_schedules = [
        Schedule(9, "00:00:00", 9, "00:00:01", ScheduleStatus(is_active=True))
    ]
    assert False is entity.charging_allowed

    # With is_active as None
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(2, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(3, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(4, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(5, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(6, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
        Schedule(7, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=None)),
    ]
    assert False is entity.charging_allowed

    # With is_active as False
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(2, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(3, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(4, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(5, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(6, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
        Schedule(7, "00:00:00", 1, "00:00:01", ScheduleStatus(is_active=False)),
    ]
    assert True is entity.charging_allowed

    # With is_active as True, and within the charge time
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(2, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(3, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(4, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(5, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(6, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
        Schedule(7, "00:00:00", 1, "23:59:59", ScheduleStatus(is_active=True)),
    ]
    assert True is entity.charging_allowed

    # With is_active as True, and outside the charge time
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 1, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(2, "00:00:00", 2, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(3, "00:00:00", 3, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(4, "00:00:00", 4, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(5, "00:00:00", 5, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(6, "00:00:00", 6, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(7, "00:00:00", 7, "00:00:00", ScheduleStatus(is_active=True)),
    ]
    assert False is entity.charging_allowed

    # With end_day wrapping round
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 7, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(2, "00:00:00", 1, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(3, "00:00:00", 2, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(4, "00:00:00", 3, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(5, "00:00:00", 4, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(6, "00:00:00", 5, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(7, "00:00:00", 6, "00:00:00", ScheduleStatus(is_active=True)),
    ]
    assert True is entity.charging_allowed

    # With end_day rolling forward
    entity.pod.charge_schedules = [
        Schedule(1, "00:00:00", 2, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(2, "00:00:00", 3, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(3, "00:00:00", 4, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(4, "00:00:00", 5, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(5, "00:00:00", 6, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(6, "00:00:00", 7, "00:00:00", ScheduleStatus(is_active=True)),
        Schedule(7, "00:00:00", 1, "00:00:00", ScheduleStatus(is_active=True)),
    ]
    assert True is entity.charging_allowed

    # Reset schedules
    entity.pod.charge_schedules = schedules

    assert 123456 == entity.unit_id
    assert "PSL-123456" == entity.psl
    assert "S7-UC-03-ACA" == entity.model
    assert "/api/pod_point/static/uc-03.png" == entity.image
    assert True is entity.connected

    entity.pod.model.name = "S7-UC-05-ACA"
    assert "S7-UC-05-ACA" == entity.model
    assert "/api/pod_point/static/uc-05.png" == entity.image

    entity.pod.model.name = "S7-1C-05-ACA"
    assert "S7-1C-05-ACA" == entity.model
    assert "/api/pod_point/static/uc-05.png" == entity.image

    entity.pod.model.name = "XX-UP-XX-XX"
    assert "/api/pod_point/static/uc.png" == entity.image

    entity.pod.model.name = "SOLO3"
    assert None == entity.image

    entity.pod.model.name = "S7-FOO-BAR"
    assert entity.image is None

    entity.pod.model.name = "S22-UC-03"
    assert entity.image is None

    entity.pod.model.name = None
    assert None == entity.image

    # A pod id of 0 must still produce a pod-scoped unique_id
    original_id = entity.pod.id
    entity.pod.id = 0
    assert entity.unique_id == "pod_point_0_PSL-123456"
    entity.pod.id = original_id

    # Test states for ev and evse suspended
    assert "charging" == entity.state
    entity.pod.charging_state = "suspended-ev"
    entity._PodPointEntity__update_attrs()
    assert entity.state == "suspended-ev"

    entity.pod.charging_state = "suspended-evse"
    entity._PodPointEntity__update_attrs()
    assert entity.state == "suspended-evse"

    entity.pod.statuses[0].key_name = "available"
    entity.pod.charging_state = "suspended-evse"
    entity._PodPointEntity__update_attrs()
    assert entity.state == "available"

    entity.pod.statuses[0].key_name = "out-of-service"
    entity.pod.charging_state = "suspended-evse"
    entity._PodPointEntity__update_attrs()
    assert entity.state == "out-of-service"

    # Test pending status
    entity.coordinator.command_sent_at[entity.pod.id] = datetime.now(tz=timezone.utc)
    entity.pod.last_message_at = datetime.now(tz=timezone.utc) - timedelta(minutes=5)
    entity._PodPointEntity__update_attrs()
    assert entity.state == "pending"

    # The charger may never send anything, such as when a command changed nothing
    entity.coordinator.command_sent_at[entity.pod.id] -= timedelta(minutes=11)
    entity.pod.last_message_at -= timedelta(minutes=11)
    entity._PodPointEntity__update_attrs()
    assert entity.state == "out-of-service"


@pytest.mark.asyncio
async def test_compare_state(hass, bypass_get_data):
    """Test compare_state of a PodPointEntity object"""
    entity: PodPointEntity = await setup_entity(hass)

    # When both states are None
    assert None == entity.compare_state(None, None)

    # When a state only is passed
    assert "foo" == entity.compare_state("foo", None)

    # When a state is unknown, it wins
    assert "foo" == entity.compare_state("foo", ATTR_STATE_OUT_OF_SERVICE)
    assert "foo" == entity.compare_state(ATTR_STATE_OUT_OF_SERVICE, "foo")

    # Test winning example
    assert ATTR_STATE_UNAVAILABLE == entity.compare_state(
        ATTR_STATE_UNAVAILABLE, ATTR_STATE_AVAILABLE
    )
    assert ATTR_STATE_UNAVAILABLE == entity.compare_state(
        ATTR_STATE_AVAILABLE, ATTR_STATE_UNAVAILABLE
    )
    assert ATTR_STATE_OUT_OF_SERVICE == entity.compare_state(
        ATTR_STATE_OUT_OF_SERVICE, ATTR_STATE_AVAILABLE
    )


def week(start_time, end_time, day_offset, is_active=True):
    """Seven schedules sharing the same window"""
    return [
        Schedule(
            day,
            start_time,
            (day - 1 + day_offset) % 7 + 1,
            end_time,
            ScheduleStatus(is_active=is_active),
        )
        for day in range(1, 8)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "now,allowed",
    [
        # Monday, so the previous day's window wraps round from Sunday
        (datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc), False),
        (datetime(2026, 12, 7, 23, 30, tzinfo=timezone.utc), True),
        # Sunday night, the window ends on Monday
        (datetime(2026, 12, 6, 23, 30, tzinfo=timezone.utc), True),
        # Midweek
        (datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 9, 6, 59, 59, 999999, tzinfo=timezone.utc), True),
        # Entities are updated just after a window ends, not exactly as it does
        (datetime(2026, 12, 9, 7, 0, 0, 500000, tzinfo=timezone.utc), False),
        (datetime(2026, 12, 9, 7, 0, 1, tzinfo=timezone.utc), False),
    ],
)
async def test_charging_allowed_overnight(hass, bypass_get_data, now, allowed):
    """The previous day's overnight window carries into today"""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = week("23:00:00", "07:00:00", 1)

    with patch("custom_components.pod_point.entity.dt_util.utcnow", return_value=now):
        assert allowed is entity.charging_allowed


@pytest.mark.asyncio
async def test_charging_is_not_allowed_in_a_blocking_window(hass, bypass_get_data):
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = week("00:00:00", "00:00:01", 0)

    now = datetime(2026, 12, 9, 0, 0, 0, 500000, tzinfo=timezone.utc)
    with patch("custom_components.pod_point.entity.dt_util.utcnow", return_value=now):
        assert entity.charging_allowed is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "now,allowed",
    [
        (datetime(2026, 12, 9, 0, 59, 59, 500000, tzinfo=timezone.utc), False),
        (datetime(2026, 12, 9, 1, 0, 0, 500000, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 9, 4, 59, 59, 500000, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 9, 5, 0, 0, 500000, tzinfo=timezone.utc), False),
    ],
)
async def test_charging_allowed_same_day(hass, bypass_get_data, now, allowed):
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = week("01:00:00", "05:00:00", 0)

    with patch("custom_components.pod_point.entity.dt_util.utcnow", return_value=now):
        assert allowed is entity.charging_allowed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "start_time,end_time", [(None, "07:00:00"), ("23:00:00", None), (None, None)]
)
async def test_charging_allowed_missing_times(
    hass, bypass_get_data, start_time, end_time
):
    """An active schedule without times does not crash"""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = week(start_time, end_time, 1)

    assert False is entity.charging_allowed


@pytest.mark.parametrize(
    "charging_state,expected",
    [
        ("charging", "charging"),
        ("CHARGING", "charging"),
        ("suspended-evse", "suspended-evse"),
        ("suspended-ev", "suspended-ev"),
        (None, "connected-waiting-for-schedule"),
    ],
)
async def test_charging_outside_the_schedule(
    hass, bypass_get_data, charging_state, expected
):
    coordinator = await coordinator_with_data(hass)
    pod = coordinator.data[0]
    pod.charging_state = charging_state
    pod.charge_override = None  # Smart charge mode
    pod.last_message_at = None
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    pod.charge_schedules = week("00:00:00", "00:00:01", 0)
    entity = PodPointEntity(coordinator, config_entry, 0)

    assert entity.extra_state_attributes[ATTR_STATE] == expected


def _assert_agrees(entity: PodPointEntity, now: datetime, expected: bool) -> None:
    """Assert entity.charging_allowed agrees with compute_charging_availability."""
    info = compute_charging_availability(entity.pod, now=now)
    expected_from_info = info.source == "smart_charging" or info.available is True
    assert expected_from_info is expected
    with patch("custom_components.pod_point.entity.dt_util.utcnow", return_value=now):
        assert entity.charging_allowed is expected


@pytest.mark.asyncio
async def test_charging_allowed_agrees_on_dst_fallback(hass, bypass_get_data):
    """charging_allowed and compute_charging_availability agree during DST fall-back."""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Europe/London"
    entity.pod.charge_schedules = [
        Schedule(7, "01:30:00", 7, "04:30:00", ScheduleStatus(is_active=True)),
    ]
    # 2026-10-25 01:15 UTC is 01:15 GMT (after first 01:30 BST = 00:30 UTC)
    _assert_agrees(entity, datetime(2026, 10, 25, 1, 15, tzinfo=timezone.utc), True)

    entity.pod.charge_schedules = [
        Schedule(7, "00:30:00", 7, "01:30:00", ScheduleStatus(is_active=True)),
    ]
    _assert_agrees(entity, datetime(2026, 10, 25, 1, 15, tzinfo=timezone.utc), False)


@pytest.mark.asyncio
async def test_charging_allowed_uses_pod_timezone_not_ha_timezone(
    hass, bypass_get_data
):
    """Pod timezone is used even when HA is configured with a different timezone."""
    await hass.config.async_set_time_zone("Europe/London")
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "America/New_York"
    entity.pod.charge_schedules = week("00:30:00", "04:30:00", 0)
    # 2026-12-23 06:00 UTC is 01:00 EST (inside 00:30-04:30), 06:00 GMT in London
    _assert_agrees(entity, datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc), True)
    # 2026-12-23 04:45 UTC is 23:45 Tue EST (outside), 04:45 GMT in London
    _assert_agrees(entity, datetime(2026, 12, 23, 4, 45, tzinfo=timezone.utc), False)


@pytest.mark.asyncio
async def test_charging_allowed_agrees_on_malformed_and_short_times(
    hass, bypass_get_data
):
    """Malformed times stay blocked; HH:MM times work for both helpers."""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"

    entity.pod.charge_schedules = [
        Schedule(3, "bad", 3, "04:00:00", ScheduleStatus(is_active=True)),
    ]
    _assert_agrees(entity, datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc), False)

    entity.pod.charge_schedules = [
        Schedule(3, "01:00", 3, "03:00", ScheduleStatus(is_active=True)),
    ]
    _assert_agrees(entity, datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 23, 4, 0, tzinfo=timezone.utc), False)


@pytest.mark.asyncio
async def test_charging_allowed_agrees_on_same_day_wrapping_and_zero_length(
    hass, bypass_get_data
):
    """Same-day wrapping (23:00-07:00) wraps; zero-length (00:00:00-00:00:00) does not."""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"

    entity.pod.charge_schedules = [
        Schedule(3, "23:00", 3, "07:00", ScheduleStatus(is_active=True)),
    ]
    _assert_agrees(entity, datetime(2026, 12, 23, 23, 30, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc), False)

    entity.pod.charge_schedules = [
        Schedule(day, "00:00:00", day, "00:00:00", ScheduleStatus(is_active=True))
        for day in range(1, 8)
    ]
    _assert_agrees(entity, datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc), False)


@pytest.mark.asyncio
async def test_charging_allowed_agrees_on_multiple_windows_same_day(
    hass, bypass_get_data
):
    """Multiple windows on the same day are all honoured."""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = [
        Schedule(3, "01:00:00", 3, "03:00:00", ScheduleStatus(is_active=True)),
        Schedule(3, "14:00:00", 3, "16:00:00", ScheduleStatus(is_active=True)),
    ]
    _assert_agrees(entity, datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc), False)
    _assert_agrees(entity, datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 23, 17, 0, tzinfo=timezone.utc), False)


@pytest.mark.asyncio
async def test_charging_allowed_agrees_on_mixed_active_inactive_days(
    hass, bypass_get_data
):
    """Pod Point allow charging all day on a day whose schedule is switched off."""
    entity: PodPointEntity = await setup_entity(hass)
    entity.pod.timezone = "Etc/UTC"
    entity.pod.charge_schedules = [
        Schedule(1, "01:00:00", 1, "03:00:00", ScheduleStatus(is_active=True)),
        Schedule(2, "01:00:00", 2, "03:00:00", ScheduleStatus(is_active=False)),
    ]
    # Monday 2026-12-21
    _assert_agrees(entity, datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc), False)
    # Tuesday 2026-12-22 (inactive day while Monday is active)
    _assert_agrees(entity, datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc), True)
    _assert_agrees(entity, datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc), True)
