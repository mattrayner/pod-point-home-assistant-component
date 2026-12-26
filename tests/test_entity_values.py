"""Tests for unknown values, long-term statistics and what the recorder stores."""

from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import Mock, patch

from homeassistant import config_entries
from homeassistant.components.dhcp import async_index_integration_matchers
from homeassistant.components.sensor import SensorStateClass
from homeassistant.data_entry_flow import FlowResultType
from podpointclient.factories import ChargeFactory
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point.const import DOMAIN
from custom_components.pod_point.diagnostics import async_get_config_entry_diagnostics
from custom_components.pod_point.sensor import (
    PodPointAccountBalanceEntity,
    PodPointChargeTimeSensor,
    PodPointCurrentEnergySensor,
    PodPointSignalStrengthSensor,
    PodPointTotalCostSensor,
    PodPointTotalEnergySensor,
)
from custom_components.pod_point.update import UPDATE_ENTITY_TYPES, PodUpdateEntity

from .const import MOCK_CONFIG
from .fixtures import CHARGES_COMPLETE_FIXTURE
from .test_coordinator import subject_with_data
from .test_quality import set_up

CLIENT = "podpointclient.client.PodPointClient"


async def test_totals_are_unknown_until_charges_are_loaded(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    coordinator.charges_loaded = False
    pod = coordinator.data[0]
    energy = PodPointTotalEnergySensor(coordinator, Mock(), 0)
    cost = PodPointTotalCostSensor(coordinator, Mock(), 0)
    time = PodPointChargeTimeSensor(coordinator, Mock(), 0)
    energy.async_write_ha_state = Mock()

    session = PodPointCurrentEnergySensor(coordinator, Mock(), 0)

    for entity in (energy, cost, time, session):
        assert entity.native_value is None
    assert cost.extra_state_attributes["amount"] is None
    assert cost.extra_state_attributes["formatted"] is None
    assert time.extra_state_attributes == {
        "raw": None,
        "formatted": None,
        "long": None,
    }
    assert cost.extra_attrs["total_kwh"] is None
    energy._handle_coordinator_update()
    assert energy.extra_attrs["total_kwh"] is None
    assert energy.extra_attrs["total_kwh_difference"] is None
    assert energy.extra_attrs["current_kwh"] is None

    # The lifetime total arriving is not a difference
    coordinator.charges_loaded = True
    pod.total_kwh = 1234.5
    energy._handle_coordinator_update()
    assert energy.native_value == 1234.5
    assert energy.extra_attrs["total_kwh_difference"] == 0.0


async def test_total_cost_keeps_the_account_currency(hass, bypass_get_data):
    hass.config.currency = "NOK"
    coordinator = await subject_with_data(hass)
    cost = PodPointTotalCostSensor(coordinator, Mock(), 0)

    assert cost.state_class == SensorStateClass.TOTAL
    assert cost.native_unit_of_measurement == "GBP"
    coordinator.user = None
    assert cost.native_unit_of_measurement == "GBP"


async def test_no_reset_time_without_charges(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    entity = PodPointCurrentEnergySensor(coordinator, Mock(), 0)
    coordinator.data[0].charges = []

    assert entity.last_reset is None


@pytest.mark.parametrize("raw,value", [(None, None), (0, 0.0), (-250, -2.5)])
async def test_balance_is_shown_as_it_is(hass, bypass_get_data, raw, value):
    coordinator = await subject_with_data(hass)
    entity = PodPointAccountBalanceEntity(coordinator, Mock())
    coordinator.user.account.balance = raw

    assert entity.native_value == value


async def test_signal_strength_is_in_dbm(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    state = Mock(signal_strength=-59, connection_quality=3)
    coordinator.data[0].connectivity_status = Mock(
        evses=[Mock(connectivity_state=state)]
    )
    entity = PodPointSignalStrengthSensor(coordinator, Mock(), 0)

    assert entity.native_value == -59
    assert entity.native_unit_of_measurement == "dBm"
    assert entity.state_class == SensorStateClass.MEASUREMENT


async def test_bulky_attributes_are_not_recorded(hass, bypass_get_data):
    await set_up(hass)

    def unrecorded(entity_id):
        return hass.states.get(entity_id).state_info["unrecorded_attributes"]

    status = "sensor.psl_123456_status"
    for name in ("connectivity_status", "charge_schedules", "statuses", "firmware"):
        assert name in unrecorded(status)
        assert name in hass.states.get(status).attributes
    assert "schedules" in unrecorded("binary_sensor.psl_123456_charging_available")
    assert "preferences" in unrecorded("sensor.pod_point_balance")


@pytest.mark.parametrize("available", [True, False])
async def test_update_reports_whether_there_is_one(hass, bypass_get_data, available):
    coordinator = await subject_with_data(hass)
    entity = PodUpdateEntity(coordinator, UPDATE_ENTITY_TYPES, Mock(), 0)
    coordinator.data[0].firmware.update_status.is_update_available = available

    assert entity.has_update is available
    coordinator.data[0].firmware = None
    assert entity.has_update is False


@pytest.mark.parametrize("reauth", [False, True])
async def test_account_without_pods(hass, reauth):
    """The password is right, so it is not reported as wrong."""
    if reauth:
        entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
        entry.add_to_hass(hass)
        entry.async_start_reauth(hass)
        await hass.async_block_till_done()
        flow = hass.config_entries.flow.async_progress()[0]
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    else:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

    with patch(f"{CLIENT}.async_credentials_verified", return_value=False):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], MOCK_CONFIG
        )

    assert flow["type"] == FlowResultType.FORM
    assert flow["errors"] == {"base": "no_pods"}


async def test_diagnostics_describe_recent_charges(hass, bypass_get_data):
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    charges = ChargeFactory().build_charges(CHARGES_COMPLETE_FIXTURE)
    charges = [charges[0] for _ in range(3)]
    charges[0].location.home = None
    charges[0].pod.id = coordinator.data[0].unit_id
    coordinator.recent_charges = charges

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert len(result["recent_charges"]) == 3
    assert result["recent_charges"][0] == {
        "starts_at": charges[0].starts_at,
        "ends_at": charges[0].ends_at,
        "kwh_used": charges[0].kwh_used,
        "duration": charges[0].duration,
        "has_cost": charges[0].energy_cost is not None,
        "home": None,
        "location_timezone": "Europe/London",
        "matches_a_pod": True,
    }


async def test_diagnostics_none_ids_do_not_match_and_none_data_is_safe(
    hass, bypass_get_data
):
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    charge = ChargeFactory().build_charges(CHARGES_COMPLETE_FIXTURE)[0]
    charge.pod.id = None
    charge.location = None
    coordinator.data[0].unit_id = None
    coordinator.recent_charges = [charge]

    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["recent_charges"][0]["matches_a_pod"] is False
    assert result["recent_charges"][0]["home"] is None
    assert result["recent_charges"][0]["location_timezone"] is None

    coordinator.data = None
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"] == []
    assert result["recent_charges"][0]["matches_a_pod"] is False


async def test_diagnostics_pod_energy_offer_and_timezone(hass, bypass_get_data):
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    pod = coordinator.data[0]
    offer = pod.connectivity_status.evses[0].energy_offer_status
    offer.until = datetime(2026, 12, 26, 10, 30, tzinfo=timezone.utc)
    pod.timezone = "Europe/London"

    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"][0]["timezone"] == "Europe/London"
    assert result["pods"][0]["energy_offer"] == {
        "offering_energy": True,
        "reason": "CHARGE_SCHEDULE",
        "until": "2026-12-26T10:30:00+00:00",
    }

    offer.until = None
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"][0]["energy_offer"]["until"] is None

    pod.connectivity_status.evses[0].energy_offer_status = None
    pod.timezone = None
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"][0]["timezone"] is None
    assert result["pods"][0]["energy_offer"] is None

    pod.connectivity_status = None
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"][0]["energy_offer"] is None


async def test_diagnostics_energy_offer_all_none_fields_returns_none(
    hass, bypass_get_data
):
    """An energyOfferStatus with all None fields is reported as None."""
    entry = await set_up(hass)
    pod = entry.runtime_data.data[0]
    offer = pod.connectivity_status.evses[0].energy_offer_status
    offer.is_offering_energy = None
    offer.reason = None
    offer.until = None

    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["pods"][0]["energy_offer"] is None


def test_dhcp_matches_on_host_name_alone():
    manifest = json.loads(
        (
            Path(__file__).parent.parent
            / "custom_components"
            / "pod_point"
            / "manifest.json"
        ).read_text(encoding="utf-8")
    )

    assert manifest["dhcp"] == [{"hostname": "podpoint-*"}]
    matchers = async_index_integration_matchers(
        [{"domain": DOMAIN, **matcher} for matcher in manifest["dhcp"]]
    )
    assert matchers.no_oui_matchers["p"] == [
        {"domain": DOMAIN, "hostname": "podpoint-*"}
    ]
