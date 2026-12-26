"""Tests for behaviour required by the integration quality scale."""

import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock, patch

import aiohttp
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
    update_coordinator,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    AuthError,
    ChargeOverrideValidationError,
    MfaRequired,
    SessionError,
)
from podpointclient.factories import ChargeFactory, FirmwareFactory, PodFactory
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point import (
    async_remove_config_entry_device,
    binary_sensor,
    select,
    sensor,
    switch,
    update,
)
from custom_components.pod_point.binary_sensor import PodPointCloudConnectionSensor
from custom_components.pod_point.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    PLATFORMS,
    SERVICE_CHARGE_NOW,
    SERVICE_STOP_CHARGE_NOW,
)
from custom_components.pod_point.diagnostics import async_get_config_entry_diagnostics

from .const import MOCK_CONFIG
from .fixtures import (
    CHARGES_COMPLETE_FIXTURE,
    FIRMWARE_COMPLETE_FIXTURE,
    POD_COMPLETE_FIXTURE,
)

CLIENT = "podpointclient.client.PodPointClient"
COORDINATOR = "custom_components.pod_point.coordinator"
INTEGRATION = Path(__file__).parent.parent / "custom_components" / DOMAIN

# Existing installs rely on these unique IDs. Changing one is a breaking change.
EXPECTED_ENTITIES = {
    "binary_sensor.psl_123456_cable_connected": "pod_point_12234_PSL-123456_cable_status",
    "binary_sensor.psl_123456_cloud_connection": "pod_point_12234_PSL-123456_cloud_connection",
    "binary_sensor.psl_123456_charging_available": "pod_point_12234_PSL-123456_charging_available",
    "sensor.psl_123456_status": "pod_point_12234_PSL-123456_status",
    "sensor.psl_123456_total_charging_time": "pod_point_12234_PSL-123456_charge_time",
    "sensor.psl_123456_total_energy": "pod_point_12234_PSL-123456_status_total_energy",
    "sensor.psl_123456_current_session_energy": "pod_point_12234_PSL-123456_status_total_energy_current_charge_energy",
    "sensor.psl_123456_signal_strength": "pod_point_12234_PSL-123456_signal_strength",
    "sensor.psl_123456_last_message_received": "pod_point_12234_PSL-123456_last_message_at",
    "sensor.psl_123456_total_cost": "pod_point_12234_PSL-123456_total_cost",
    "sensor.psl_123456_last_completed_charge_cost": "pod_point_12234_PSL-123456_last_complete_charge_cost",
    "sensor.psl_123456_charge_mode": "pod_point_12234_PSL-123456_charge_mode",
    "sensor.psl_123456_boost_end_time": "pod_point_12234_PSL-123456_override_end_time",
    "sensor.psl_123456_charge_schedule": "pod_point_12234_PSL-123456_charge_schedule",
    "sensor.psl_123456_charging_available_from": "pod_point_12234_PSL-123456_charging_available_from",
    "sensor.psl_123456_charging_available_to": "pod_point_12234_PSL-123456_charging_available_to",
    "sensor.pod_point_balance": "1a756c9b-dfac-4c2a-ba13-9cdcc2399366",
    "switch.psl_123456_charging_allowed": "pod_point_12234_PSL-123456_charging_allowed",
    "switch.psl_123456_smart_charging": "pod_point_12234_PSL-123456_smart_charge_mode",
    "update.psl_123456_firmware_update": "pod_point_12234_PSL-123456_update",
}


EXPECTED_NAMES = {
    "binary_sensor.psl_123456_cable_connected": "PSL-123456 Cable connected",
    "binary_sensor.psl_123456_cloud_connection": "PSL-123456 Cloud connection",
    "binary_sensor.psl_123456_charging_available": "PSL-123456 Charging available",
    "sensor.psl_123456_status": "PSL-123456 Status",
    "sensor.psl_123456_total_charging_time": "PSL-123456 Total charging time",
    "sensor.psl_123456_total_energy": "PSL-123456 Total energy",
    "sensor.psl_123456_current_session_energy": "PSL-123456 Current session energy",
    "sensor.psl_123456_signal_strength": "PSL-123456 Signal strength",
    "sensor.psl_123456_last_message_received": "PSL-123456 Last message received",
    "sensor.psl_123456_total_cost": "PSL-123456 Total cost",
    "sensor.psl_123456_last_completed_charge_cost": "PSL-123456 Last completed charge cost",
    "sensor.psl_123456_charge_mode": "PSL-123456 Charge mode",
    "sensor.psl_123456_boost_end_time": "PSL-123456 Boost end time",
    "sensor.psl_123456_charge_schedule": "PSL-123456 Charge schedule",
    "sensor.psl_123456_charging_available_from": "PSL-123456 Charging available from",
    "sensor.psl_123456_charging_available_to": "PSL-123456 Charging available to",
    "sensor.pod_point_balance": "Pod Point balance",
    "switch.psl_123456_charging_allowed": "PSL-123456 Charging allowed",
    "switch.psl_123456_smart_charging": "PSL-123456 Smart charging",
    "update.psl_123456_firmware_update": "PSL-123456 Firmware update",
}


async def set_up(hass, data=MOCK_CONFIG):
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, entry_id="test", unique_id="test@example.com"
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_identifiers_are_unchanged(hass, bypass_get_data):
    await set_up(hass)

    entities = er.async_entries_for_config_entry(er.async_get(hass), "test")
    assert {e.entity_id: e.unique_id for e in entities} == EXPECTED_ENTITIES
    disabled = {e.entity_id for e in entities if e.disabled}
    assert disabled == {
        "sensor.psl_123456_signal_strength",
        "sensor.psl_123456_last_message_received",
    }
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), "test")
    assert [device.identifiers for device in devices] == [{(DOMAIN, "123456789")}]
    for entity_id, name in EXPECTED_NAMES.items():
        if entity_id not in disabled:
            assert hass.states.get(entity_id).name == name


def test_every_translation_key_is_translated():
    strings = json.loads((INTEGRATION / "translations" / "en.json").read_text())
    icons = json.loads((INTEGRATION / "icons.json").read_text())

    for platform, keys in icons["entity"].items():
        assert set(keys) <= set(strings["entity"][platform])
    assert set(strings["entity"]) == set(PLATFORMS)
    for section in ("data", "data_description"):
        assert set(PLATFORMS) <= set(strings["options"]["step"]["user"][section])


async def test_actions_exist_without_an_entry(hass):
    assert await async_setup_component(hass, DOMAIN, {})

    for service in (SERVICE_CHARGE_NOW, SERVICE_STOP_CHARGE_NOW):
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(
                DOMAIN, service, {"config_entry_id": "nope"}, blocking=True
            )
        assert error.value.translation_key == "entry_not_found"


async def test_action_on_unloaded_entry(hass, bypass_get_data):
    entry = await set_up(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED

    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_STOP_CHARGE_NOW,
            {"config_entry_id": "test"},
            blocking=True,
        )
    assert error.value.translation_key == "entry_not_loaded"


@pytest.mark.parametrize(
    "raised,key",
    [
        (ApiConnectionError("boom"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (APIError(500, "boom"), "command_rejected"),
        (APIError("rejected", status=400), "command_rejected"),
        (APIError("not JSON", status=200), "cannot_connect"),
        (ApiServerError(503, "boom"), "cannot_connect"),
        (ChargeOverrideValidationError(), "command_rejected"),
        (AuthError(401, "boom"), "auth_failed"),
        (SessionError(401, "boom"), "auth_failed"),
    ],
)
@pytest.mark.parametrize(
    "method,call",
    [
        (
            "async_set_schedule",
            ("switch", "turn_off", {"entity_id": "switch.psl_123456_charging_allowed"}),
        ),
        (
            "async_set_charge_override",
            (DOMAIN, SERVICE_CHARGE_NOW, {"config_entry_id": "test", "hours": 1}),
        ),
    ],
)
async def test_action_errors(hass, bypass_get_data, method, call, raised, key):
    await set_up(hass)

    with patch(f"{CLIENT}.{method}", side_effect=raised), pytest.raises(
        HomeAssistantError
    ) as error:
        await hass.services.async_call(*call, blocking=True)

    assert error.value.translation_key == key
    await hass.async_block_till_done()
    reauth = [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == config_entries.SOURCE_REAUTH
    ]
    assert len(reauth) == (1 if key == "auth_failed" else 0)


@pytest.mark.parametrize(
    "raised",
    [
        ApiConnectionError("secret"),
        APIError("secret", status=200),
        aiohttp.ClientPayloadError("secret"),
        TimeoutError(),
        ValueError("secret"),
    ],
)
async def test_unavailable_is_logged_once(hass, bypass_get_data, caplog, raised):
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    caplog.clear()

    with patch(f"{CLIENT}.async_get_all_pods", side_effect=raised):
        await coordinator.async_refresh()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.psl_123456_status").state == "unavailable"

    await coordinator.async_refresh()

    # Home Assistant 2026.12 logs an unreachable service at info, not error
    problems = [
        r
        for r in caplog.records
        if r.levelname in ("WARNING", "ERROR") or "is unavailable" in r.getMessage()
    ]
    assert len(problems) == 1
    assert "secret" not in problems[0].getMessage()
    assert caplog.text.count("Fetching pod_point data recovered") == 1


async def test_diagnostics_hold_no_personal_data(hass, bypass_get_data):
    entry = await set_up(hass, {**MOCK_CONFIG, CONF_REFRESH_TOKEN: "very-secret-token"})
    coordinator = entry.runtime_data
    pod = coordinator.data[0]
    charge = coordinator.recent_charges[0]
    charge.location.address.business_name = "Secret Street 42"

    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result, default=str)

    for secret in (
        MOCK_CONFIG[CONF_EMAIL],
        MOCK_CONFIG[CONF_PASSWORD],
        "very-secret-token",
        pod.ppid,
        pod.firmware.serial_number,
        entry.runtime_data.user.account.uid,
        "Secret Street 42",
        '"lat"',
        '"lng"',
        '"address"',
        '"street"',
        '"postcode"',
        '"city"',
        '"business_name"',
    ):
        assert secret not in text
    assert result["pods"][0]["model"] == pod.model.name
    assert result["pods"][0]["timezone"] == pod.timezone
    assert result["recent_charges"][0]["location_timezone"] == charge.location.timezone


async def test_diagnostics_count_charges(hass, bypass_get_data):
    def build_charges():
        charges = ChargeFactory().build_charges(CHARGES_COMPLETE_FIXTURE)[:3]
        for number, charge in enumerate(charges):
            charge.id = number + 1
            charge.location.home = number != 0
            charge.pod.id = POD_COMPLETE_FIXTURE["unit_id"] if number != 2 else 999
        return charges

    with patch(
        f"{CLIENT}.async_get_all_charges", side_effect=lambda **_: build_charges()
    ), patch(f"{CLIENT}.async_get_charges", side_effect=lambda **_: build_charges()):
        entry = await set_up(hass)
        expected = {"fetched": 3, "home": 2, "home_not_matched_to_a_pod": 1}
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["charges"] == expected

        # Charges fetched again are only counted once
        await entry.runtime_data.async_refresh()
        result = await async_get_config_entry_diagnostics(hass, entry)
        assert result["charges"] == expected


async def start_reconfigure(hass, bypass=True):
    entry = await set_up(hass, {**MOCK_CONFIG, CONF_REFRESH_TOKEN: "old"})
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "user"
    return entry, result["flow_id"]


async def test_reconfigure(hass, bypass_get_data):
    entry, flow_id = await start_reconfigure(hass)
    data = {CONF_EMAIL: MOCK_CONFIG[CONF_EMAIL], CONF_PASSWORD: "new"}

    result = await hass.config_entries.flow.async_configure(flow_id, data)
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert dict(entry.data) == data
    assert entry.unique_id == "test@example.com"


async def test_reconfigure_rejects_another_account(hass, bypass_get_data):
    _, flow_id = await start_reconfigure(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_EMAIL: "other@example.com", CONF_PASSWORD: "new"}
    )

    assert result["reason"] == "wrong_account"


@pytest.mark.parametrize(
    "raised,error",
    [
        (MfaRequired(), "mfa_unsupported"),
        (ApiConnectionError("boom"), "cannot_connect"),
        (AuthError(400, "boom"), "auth"),
        (ValueError("secret"), "unknown"),
    ],
)
async def test_flow_recovers_from_errors(hass, bypass_get_data, raised, error):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(f"{CLIENT}.async_credentials_verified", side_effect=raised):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], MOCK_CONFIG
        )
    assert result["errors"] == {"base": error}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], MOCK_CONFIG
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MOCK_CONFIG[CONF_EMAIL]


async def test_stale_devices_are_removed(hass, bypass_get_data):
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    gone = registry.async_get_or_create(
        config_entry_id="test", identifiers={(DOMAIN, "gone")}, name="PSL-GONE"
    )
    # Created while the firmware was unavailable, so identified by PPID
    current = registry.async_get_or_create(
        config_entry_id="test",
        identifiers={(DOMAIN, "PSL-123456")},
        name="PSL-123456",
    )

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(gone.id) is not None
    await entry.runtime_data.async_refresh()
    await entry.runtime_data.async_refresh()

    assert registry.async_get(gone.id) is None
    assert registry.async_get(current.id) is not None
    assert not await async_remove_config_entry_device(hass, entry, current)
    entry.runtime_data.data = PodFactory().build_pods(
        {"pods": [{**POD_COMPLETE_FIXTURE, "ppid": "PSL-2"}]}
    )
    assert await async_remove_config_entry_device(hass, entry, current)


async def test_dhcp_discovery_when_already_set_up(hass, bypass_get_data):
    await set_up(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip="192.168.0.2", hostname="podpoint-1", macaddress="acd074000000"
        ),
    )

    assert result["reason"] == "already_configured"


async def test_cloud_connection_without_data(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    sensor = PodPointCloudConnectionSensor(coordinator, Mock(), 0)

    coordinator.data[0].connectivity_status = None
    assert sensor.is_on is None

    with patch.object(PodPointCloudConnectionSensor, "pod", None):
        assert sensor.is_on is None


@pytest.mark.parametrize("platform", [binary_sensor, sensor, update])
async def test_no_entities_while_offline(hass, platform):
    add = Mock()
    entry = Mock(runtime_data=Mock(online=False))

    await platform.async_setup_entry(hass, entry, add)

    add.assert_not_called()


async def test_charging_cannot_be_blocked_during_override(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    entity = switch.PodPointChargingAllowedSwitch(coordinator, Mock(), 0)

    with patch.object(
        switch.PodPointChargingAllowedSwitch, "_override_to_on", return_value=True
    ), pytest.raises(ServiceValidationError):
        await entity.async_turn_off()


@pytest.mark.parametrize(
    "raised",
    [APIError("not JSON", status=200), ApiServerError(429, "slow down")],
)
async def test_unreadable_reply_is_cannot_connect(hass, bypass_get_data, raised):
    coordinator = (await set_up(hass)).runtime_data

    with patch(f"{CLIENT}.async_get_all_pods", side_effect=raised):
        await coordinator.async_refresh()

    assert coordinator.last_exception.translation_key == "cannot_connect"
    assert coordinator.online is False


async def test_stale_device_removal_avoids_removed_api(hass, bypass_get_data):
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    gone = registry.async_get_or_create(
        config_entry_id="test", identifiers={(DOMAIN, "gone")}, name="PSL-GONE"
    )

    with patch.object(
        registry, "async_remove_device", wraps=registry.async_remove_device
    ) as remove, patch.object(
        registry, "async_update_device", wraps=registry.async_update_device
    ) as update_device:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.async_refresh()
        await entry.runtime_data.async_refresh()

    remove.assert_any_call(gone.id)
    assert not any(
        "remove_config_entry_id" in call.kwargs for call in update_device.call_args_list
    )


@pytest.mark.parametrize(
    "raised,unreachable",
    [
        (ApiConnectionError("boom"), True),
        (ApiServerError(503, "boom"), True),
        (aiohttp.ClientPayloadError("boom"), True),
        (TimeoutError(), True),
        (APIError("not JSON", status=200), False),
        (ValueError("boom"), False),
    ],
)
async def test_unreachable_errors(hass, bypass_get_data, raised, unreachable):
    class Unreachable(UpdateFailed):
        """Stands in for the class on any Home Assistant version."""

    coordinator = (await set_up(hass)).runtime_data

    with patch(f"{COORDINATOR}.UpdateFailedUnreachable", Unreachable), patch(
        f"{CLIENT}.async_get_all_pods", side_effect=raised
    ):
        await coordinator.async_refresh()

    assert isinstance(coordinator.last_exception, Unreachable) is unreachable


@pytest.mark.parametrize("available", [True, False])
def test_unreachable_import_fallback(monkeypatch, available):
    class Unreachable(UpdateFailed):
        """Stands in for the class added in Home Assistant 2026.12."""

    if available:
        monkeypatch.setattr(
            update_coordinator, "UpdateFailedUnreachable", Unreachable, raising=False
        )
    else:
        monkeypatch.delattr(
            update_coordinator, "UpdateFailedUnreachable", raising=False
        )

    # Load a separate copy, so the module used by other tests is left alone
    spec = importlib.util.spec_from_file_location(
        f"{COORDINATOR}_copy", INTEGRATION / "coordinator.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    expected = Unreachable if available else UpdateFailed
    assert module.UpdateFailedUnreachable is expected


@pytest.mark.parametrize("supported", [True, False])
async def test_firmware_issue_config_entry(hass, bypass_get_data, supported):
    firmware = FirmwareFactory().build_firmwares(FIRMWARE_COMPLETE_FIXTURE)
    firmware[0].update_status.is_update_available = True

    # The registry is mocked as older versions do not accept config_entry_id
    with patch(f"{CLIENT}.async_get_firmware", return_value=firmware), patch(
        f"{COORDINATOR}.ISSUES_HAVE_CONFIG_ENTRY", supported
    ), patch(f"{COORDINATOR}.ir.async_create_issue") as create_issue:
        await set_up(hass)

    create_issue.assert_called_once()
    assert create_issue.call_args.kwargs.get("config_entry_id") == (
        "test" if supported else None
    )
    assert ("config_entry_id" in create_issue.call_args.kwargs) is supported


async def test_firmware_issue_on_this_version(hass, bypass_get_data):
    firmware = FirmwareFactory().build_firmwares(FIRMWARE_COMPLETE_FIXTURE)
    firmware[0].update_status.is_update_available = True

    with patch(f"{CLIENT}.async_get_firmware", return_value=firmware):
        await set_up(hass)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, "firmware_update_PSL-123456")
    assert issue is not None
    assert getattr(issue, "config_entry_id", None) == (
        "test" if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 11) else None
    )


async def test_diagnostics_before_setup_has_succeeded(hass):
    """Diagnostics still download while setup is failing, without secrets."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert list(result) == ["entry"]
    assert MOCK_CONFIG["password"] not in str(result)
