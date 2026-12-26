"""Test pod_point sensors."""

from datetime import datetime, timedelta, timezone
from typing import List
from unittest.mock import Mock

from homeassistant.components.sensor import (
    SensorStateClass,
    SensorDeviceClass,
)
from homeassistant.const import (
    UnitOfEnergy,
)
from podpointclient.charge_override import ChargeOverride
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point.const import (
    ATTR_STATE,
    ATTR_STATE_AVAILABLE,
    ATTR_STATE_CHARGING,
    ATTR_STATE_CONNECTED_WAITING,
    ATTR_STATE_IDLE,
    ATTR_STATE_OUT_OF_SERVICE,
    ATTR_STATE_PENDING,
    ATTR_STATE_SUSPENDED_EV,
    ATTR_STATE_SUSPENDED_EVSE,
    ATTR_STATE_UNAVAILABLE,
    ATTR_STATE_WAITING,
    DOMAIN,
)
from custom_components.pod_point.sensor import (
    PodPointAccountBalanceEntity,
    PodPointChargeOverrideEntity,
    PodPointChargeTimeSensor,
    PodPointCurrentEnergySensor,
    PodPointLastCompleteChargeCostSensor,
    PodPointSensor,
    PodPointSignalStrengthSensor,
    PodPointTotalCostSensor,
    PodPointTotalEnergySensor,
    PodPointVehicleBatterySensor,
    PodPointVehicleChargeLimitSensor,
    async_setup_entry,
)

from .const import MOCK_CONFIG
from .test_coordinator import subject_with_data as coordinator_with_data


async def setup_sensors(hass) -> List[PodPointSensor]:
    """Setup sensors within the test environment"""
    coordinator = await coordinator_with_data(hass)

    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    config_entry.runtime_data = coordinator

    mock = Mock()

    await async_setup_entry(hass, config_entry, mock)

    sensors: list[PodPointSensor | PodPointAccountBalanceEntity] = mock.call_args_list[
        0
    ][0][0]

    return (config_entry, sensors)


@pytest.mark.asyncio
async def test_sensor_creation(hass, bypass_get_data):
    """Test that the expected number of sensors is created"""

    _, sensors = await setup_sensors(hass)

    assert 14 == len(sensors)


@pytest.mark.asyncio
async def test_status_pod_sensor(hass, bypass_get_data):
    """Tests for pod status sensor."""
    _, sensors = await setup_sensors(hass)

    [status, _, _, _, _, _, _, _, _, _, _, _, _, _] = sensors

    assert SensorDeviceClass.ENUM == status.device_class
    assert "pod_point_12234_PSL-123456_status" == status.unique_id
    assert "status" == status.translation_key
    assert "charging" == status.native_value

    assert status.icon is None
    assert "/api/pod_point/static/uc-03.png" == status.entity_picture

    status.pod.model.name = "XX-UC-XX-XX"
    assert "/api/pod_point/static/uc.png" == status.entity_picture

    status.pod.model.name = "XX-2C-XX-XX"
    assert "/api/pod_point/static/2c.png" == status.entity_picture

    status.pod.model.name = "XX-1C-XX-XX"
    assert "/api/pod_point/static/2c.png" == status.entity_picture

    status.pod.model.name = "XX-XX-XX-XX"
    assert status.entity_picture is None

    assert [
        ATTR_STATE_AVAILABLE,
        ATTR_STATE_UNAVAILABLE,
        ATTR_STATE_CHARGING,
        ATTR_STATE_OUT_OF_SERVICE,
        ATTR_STATE_WAITING,
        ATTR_STATE_CONNECTED_WAITING,
        ATTR_STATE_SUSPENDED_EV,
        ATTR_STATE_SUSPENDED_EVSE,
        ATTR_STATE_IDLE,
        ATTR_STATE_PENDING,
        "charge-override",
    ] == status.options

    status.extra_attrs[ATTR_STATE] = "charge-override"
    assert "charge-override" == status.native_value

    status.extra_attrs[ATTR_STATE] = "a-future-status"
    assert None is status.native_value


@pytest.mark.asyncio
async def test_total_energy_pod_sensor(hass, bypass_get_data):
    """Tests for pod total eergy sensor."""
    _, sensors = await setup_sensors(hass)

    total_energy: PodPointTotalEnergySensor
    [_, _, total_energy, _, _, _, _, _, _, _, _, _, _, _] = sensors

    total_energy.async_write_ha_state = Mock()
    total_energy._handle_coordinator_update()
    assert {
        "attribution": "Data provided by https://pod-point.com/",
        "current_kwh": 0.0,
        "id": 12234,
        "integration": "pod_point",
        "suggested_area": "Outside",
        "total_kwh": 0.0,
        "total_kwh_difference": 0.0,
    } == total_energy.extra_attrs

    assert "pod_point_12234_PSL-123456_status_total_energy" == total_energy.unique_id

    assert "total_energy" == total_energy.translation_key

    assert SensorDeviceClass.ENERGY == total_energy.device_class
    assert total_energy.icon is None
    assert SensorStateClass.TOTAL == total_energy.state_class
    assert 0.0 == total_energy.native_value
    assert UnitOfEnergy.KILO_WATT_HOUR == total_energy.native_unit_of_measurement
    assert True is total_energy.is_on

    # A pending command does not unplug the car
    total_energy.extra_attrs[ATTR_STATE] = "pending"
    assert True is total_energy.is_on

    total_energy.pod.statuses[0].key_name = "available"
    assert False is total_energy.is_on

    assert total_energy.options is None


@pytest.mark.asyncio
async def test_current_energy_pod_sensor(hass, bypass_get_data):
    """Tests for pod current energy sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, current_energy, _, _, _, _, _, _, _, _, _, _] = sensors

    assert (
        "pod_point_12234_PSL-123456_status_total_energy_current_charge_energy"
        == current_energy.unique_id
    )

    assert "current_energy" == current_energy.translation_key

    assert SensorDeviceClass.ENERGY == current_energy.device_class
    assert current_energy.icon is None
    assert SensorStateClass.TOTAL == current_energy.state_class
    assert 0.0 == current_energy.native_value

    assert current_energy.options is None


@pytest.mark.asyncio
async def test_total_charge_time_pod_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    [_, charge_time, _, _, _, _, _, _, _, _, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_charge_time" == charge_time.unique_id

    assert "completed_charge_time" == charge_time.translation_key

    assert "duration" == charge_time.device_class
    assert 0 == charge_time.native_value
    assert {
        "formatted": "0:00:00",
        "long": "0s",
        "raw": 0,
    } == charge_time.extra_state_attributes

    charge_time.pod.total_charge_seconds = 61
    assert 61 == charge_time.native_value
    assert {
        "formatted": "0:01:01",
        "long": "1 minute, 1 second",
        "raw": 61,
    } == charge_time.extra_state_attributes

    charge_time.pod.total_charge_seconds = 9945
    assert 9945 == charge_time.native_value
    assert {
        "formatted": "2:45:45",
        "long": "2 hours, 45 minutes, 45 seconds",
        "raw": 9945,
    } == charge_time.extra_state_attributes

    charge_time.pod.total_charge_seconds = 175545
    assert 175545 == charge_time.native_value
    assert {
        "formatted": "2 days, 0:45:45",
        "long": "2 days, 45 minutes, 45 seconds",
        "raw": 175545,
    } == charge_time.extra_state_attributes

    charge_time.pod.total_charge_seconds = 2764800
    assert 2764800 == charge_time.native_value
    assert {
        "formatted": "32 days, 0:00:00",
        "long": "1 month, 2 days",
        "raw": 2764800,
    } == charge_time.extra_state_attributes

    charge_time.pod.total_charge_seconds = 66355200
    assert 66355200 == charge_time.native_value
    assert {
        "formatted": "768 days, 0:00:00",
        "long": "2 years, 1 month, 8 days",
        "raw": 66355200,
    } == charge_time.extra_state_attributes


@pytest.mark.asyncio
async def test_total_cost_pod_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, _, _, total_cost, _, _, _, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_total_cost" == total_cost.unique_id

    assert "total_cost" == total_cost.translation_key

    assert "monetary" == total_cost.device_class
    assert 0 == total_cost.native_value
    assert {
        "amount": 0.0,
        "currency": "GBP",
        "formatted": "0.0 GBP",
        "raw": 0,
    } == total_cost.extra_state_attributes

    total_cost.pod.total_cost = 61
    assert 0.61 == total_cost.native_value
    assert {
        "amount": 0.61,
        "currency": "GBP",
        "formatted": "0.61 GBP",
        "raw": 61,
    } == total_cost.extra_state_attributes

    total_cost.pod.total_cost = 9945
    assert 99.45 == total_cost.native_value
    assert {
        "amount": 99.45,
        "currency": "GBP",
        "formatted": "99.45 GBP",
        "raw": 9945,
    } == total_cost.extra_state_attributes

    total_cost.pod.total_cost = 175545
    assert 1755.45 == total_cost.native_value
    assert {
        "amount": 1755.45,
        "currency": "GBP",
        "formatted": "1755.45 GBP",
        "raw": 175545,
    } == total_cost.extra_state_attributes

    total_cost.pod.total_cost = 2764800
    assert 27648.00 == total_cost.native_value
    assert {
        "amount": 27648.0,
        "currency": "GBP",
        "formatted": "27648.0 GBP",
        "raw": 2764800,
    } == total_cost.extra_state_attributes

    assert total_cost.currency == "GBP"


@pytest.mark.asyncio
async def test_last_charge_cost_pod_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, _, _, _, last_charge, _, _, _, _, _, _] = sensors

    assert (
        "pod_point_12234_PSL-123456_last_complete_charge_cost" == last_charge.unique_id
    )

    assert "last_completed_charge_cost" == last_charge.translation_key

    assert "monetary" == last_charge.device_class
    assert last_charge.native_value is None
    assert {
        "amount": None,
        "currency": "GBP",
        "formatted": None,
        "raw": None,
    } == last_charge.extra_state_attributes

    setattr(last_charge.pod, "last_charge_cost", 9945)
    assert 99.45 == last_charge.native_value
    assert {
        "amount": 99.45,
        "currency": "GBP",
        "formatted": "99.45 GBP",
        "raw": 9945,
    } == last_charge.extra_state_attributes

    assert last_charge.currency == "GBP"


@pytest.mark.asyncio
async def test_balance_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, _, _, _, _, _, _, _, _, _, balance] = sensors

    assert "1a756c9b-dfac-4c2a-ba13-9cdcc2399366" == balance.unique_id

    assert "account_balance" == balance.translation_key

    assert "monetary" == balance.device_class
    assert 1.73 == balance.native_value
    # Populated as soon as the entity is created
    assert balance.extra_state_attributes["account"] == {
        "balance": 173,
        "currency": "GBP",
    }

    balance.user.account.balance = 9945
    assert 99.45 == balance.native_value

    assert balance.native_unit_of_measurement == "GBP"


@pytest.mark.asyncio
async def test_charge_override_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    override: PodPointChargeOverrideEntity
    [_, _, _, _, _, _, _, _, _, override, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_override_end_time" == override.unique_id

    assert "charge_override_end_time" == override.translation_key

    assert SensorDeviceClass.TIMESTAMP == override.device_class
    assert override.native_value is None
    assert override.extra_state_attributes == {"charge_override": None}

    ends_at = datetime.now().astimezone() + timedelta(hours=3)

    charge_override = ChargeOverride(
        {
            "ppid": "PSL-123456",
            "requested_at": datetime.now().astimezone().isoformat(),
            "received_at": datetime.now().astimezone().isoformat(),
            "ends_at": ends_at.isoformat(),
        }
    )
    override.pod.charge_override = charge_override
    assert override.native_value == ends_at


@pytest.mark.asyncio
async def test_charge_mode_value_sensor(hass, bypass_get_data):
    """Tests for pod charge mode sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, _, _, _, _, mode, _, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_charge_mode" == mode.unique_id

    assert "charge_mode" == mode.translation_key

    assert "enum" == mode.device_class
    assert "Smart" == mode.native_value
    assert mode.extra_state_attributes == {"charge_override": None}


@pytest.mark.asyncio
async def test_signal_strength_sensor(hass, bypass_get_data):
    """Tests for pod signal strength sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, signal_strength, _, _, _, _, _, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_signal_strength" == signal_strength.unique_id

    assert "signal_strength" == signal_strength.translation_key

    assert SensorDeviceClass.SIGNAL_STRENGTH == signal_strength.device_class
    assert signal_strength.icon is None
    assert signal_strength.native_value is None
    assert signal_strength.extra_state_attributes == {
        "attribution": "Data provided by https://pod-point.com/",
        "connection_quality": None,
        "integration": "pod_point",
        "signal_strength": None,
    }


@pytest.mark.asyncio
async def test_last_message_sensor(hass, bypass_get_data):
    """Tests for pod total charge time sensor."""
    _, sensors = await setup_sensors(hass)

    [_, _, _, _, _, last_message, _, _, _, _, _, _, _, _] = sensors

    assert "pod_point_12234_PSL-123456_last_message_at" == last_message.unique_id

    assert "last_message_received" == last_message.translation_key

    assert SensorDeviceClass.TIMESTAMP == last_message.device_class
    assert None == last_message.native_value
    assert last_message.extra_state_attributes == {
        "attribution": "Data provided by https://pod-point.com/",
        "integration": "pod_point",
        "last_message_received": None,
    }


@pytest.mark.parametrize(
    "account_currency,expected", [("EUR", "EUR"), (None, "NOK"), ("", "NOK")]
)
async def test_cost_sensors_use_the_account_currency(
    hass, bypass_get_data, account_currency, expected
):
    """A currency stored by an older release is ignored"""
    hass.config.currency = "NOK"
    config_entry, sensors = await setup_sensors(hass)
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options={"currency": "USD"})
    config_entry.runtime_data.user.account.currency = account_currency

    for cost in (sensors[6], sensors[7]):
        assert cost.native_unit_of_measurement == expected
        assert cost.extra_state_attributes["currency"] == expected

    # Only the total has long-term statistics
    assert sensors[6].state_class == SensorStateClass.TOTAL
    assert sensors[7].state_class is None


@pytest.mark.asyncio
async def test_total_energy_initial_diff_is_zero_when_loaded(hass, bypass_get_data):
    """Initial total_kwh_diff is 0.0 (not lifetime total) when charges are loaded."""
    coordinator = await coordinator_with_data(hass)
    coordinator.data[0].total_kwh = 42.5
    coordinator.charges_loaded = True
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    sensor = PodPointTotalEnergySensor(coordinator, config_entry, 0)
    assert sensor.total_kwh_diff == 0.0

    coordinator.charges_loaded = False
    unloaded = PodPointTotalEnergySensor(coordinator, config_entry, 0)
    assert unloaded.total_kwh_diff is None


@pytest.mark.asyncio
async def test_energy_sensors_clean_attrs_on_init(hass, bypass_get_data):
    """Total and current energy sensors expose clean attrs immediately after __init__."""
    coordinator = await coordinator_with_data(hass)
    coordinator.data[0].total_kwh = 42.5
    coordinator.charges_loaded = True
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    for cls in (PodPointTotalEnergySensor, PodPointCurrentEnergySensor):
        sensor = cls(coordinator, config_entry, 0)
        assert "total_kwh_difference" in sensor.extra_state_attributes
        assert sensor.extra_state_attributes["total_kwh_difference"] == 0.0
        for raw_key in ("charge_schedules", "firmware", "statuses"):
            assert raw_key not in sensor.extra_state_attributes


@pytest.mark.asyncio
async def test_sensor_suggested_display_precision(hass, bypass_get_data):
    """Numeric sensors declare expected suggested_display_precision."""
    _, sensors = await setup_sensors(hass)
    expected = {
        PodPointTotalEnergySensor: 2,
        PodPointCurrentEnergySensor: 2,
        PodPointTotalCostSensor: 2,
        PodPointLastCompleteChargeCostSensor: 2,
        PodPointAccountBalanceEntity: 2,
        PodPointSignalStrengthSensor: 0,
        PodPointChargeTimeSensor: 0,
    }
    by_type = {type(sensor): sensor for sensor in sensors}
    for cls, precision in expected.items():
        assert by_type[cls].suggested_display_precision == precision


async def test_boost_which_has_ended_has_no_end_time(hass, bypass_get_data, freezer):
    """Pod Point can still return a boost after its end"""
    freezer.move_to("2026-07-06 12:30:00+00:00")
    _, sensors = await setup_sensors(hass)
    override = next(s for s in sensors if isinstance(s, PodPointChargeOverrideEntity))
    override.pod.charge_override = ChargeOverride(
        data={
            "requested_at": "2026-07-06T12:00:00Z",
            "ends_at": "2026-07-06T13:00:00Z",
        }
    )
    assert override.native_value == datetime(2026, 7, 6, 13, tzinfo=timezone.utc)

    freezer.move_to("2026-07-06 13:01:00+00:00")
    assert override.native_value is None


@pytest.mark.asyncio
async def test_vehicle_charge_limit_has_no_state_class(hass, bypass_get_data):
    """Charge limit is a static setpoint and has no state_class."""
    coordinator = await coordinator_with_data(hass)
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    battery = PodPointVehicleBatterySensor(coordinator, config_entry, 0)
    limit = PodPointVehicleChargeLimitSensor(coordinator, config_entry, 0)

    assert battery.state_class == SensorStateClass.MEASUREMENT
    assert limit.state_class is None


@pytest.mark.asyncio
async def test_total_cost_unit_is_none_before_account_loads(hass, bypass_get_data):
    """Total cost has no unit of measurement until the account is loaded."""
    coordinator = await coordinator_with_data(hass)
    coordinator.user = None
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")

    sensor = PodPointTotalCostSensor(coordinator, config_entry, 0)
    assert sensor.native_unit_of_measurement is None
