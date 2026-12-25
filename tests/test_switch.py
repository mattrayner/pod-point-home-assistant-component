"""Test pod_point switch."""

from time import sleep
from unittest.mock import patch

from homeassistant.components.switch import SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.exceptions import HomeAssistantError
from podpointclient.pod import Pod
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point.const import DOMAIN, SWITCH

from .const import MOCK_CONFIG


@pytest.mark.asyncio
@pytest.mark.enable_socket
async def test_allow_charging_switch(hass, bypass_get_data):
    """Test allow charging switch"""
    # Create a mock entry so we don't have to go through config flow
    print("CREATE CONFIG ENTRY")
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)
    print("---> SETUP CONFIG ENTRY")
    await hass.config_entries.async_setup(config_entry.entry_id)
    print("---> WAIT")
    waited = await hass.async_block_till_done()
    print(f"---> WAITED {waited}")

    # Functions/objects can be patched directly in test code as well and can be used to test
    # additional things, like whether a function was called or what arguments it was called with
    with patch("podpointclient.client.PodPointClient.async_set_schedule") as title_func:
        await hass.services.async_call(
            SWITCH,
            SERVICE_TURN_OFF,
            service_data={ATTR_ENTITY_ID: "switch.psl_123456_charging_allowed"},
            blocking=True,
        )
        assert title_func.called

        flag = title_func.call_args.kwargs["enabled"]
        pod_type = type(title_func.call_args.kwargs["pod"])
        assert True == flag
        assert Pod == pod_type

        title_func.reset_mock()

        await hass.services.async_call(
            SWITCH,
            SERVICE_TURN_ON,
            service_data={ATTR_ENTITY_ID: "switch.psl_123456_charging_allowed"},
            blocking=True,
        )
        assert title_func.called

        flag = title_func.call_args.kwargs["enabled"]
        pod_type = type(title_func.call_args.kwargs["pod"])
        assert False == flag
        assert Pod == pod_type


@pytest.mark.asyncio
@pytest.mark.enable_socket
async def test_charge_mode_switch(hass, bypass_get_data):
    """Test charge mode switch"""
    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    # Functions/objects can be patched directly in test code as well and can be used to test
    # additional things, like whether a function was called or what arguments it was called with
    with patch(
        "podpointclient.client.PodPointClient.async_set_charge_mode_smart"
    ) as smart_mode_func:
        await hass.services.async_call(
            SWITCH,
            SERVICE_TURN_ON,
            service_data={ATTR_ENTITY_ID: "switch.psl_123456_smart_charging"},
            blocking=True,
        )
        assert smart_mode_func.called

        pod_type = type(smart_mode_func.call_args.args[0])
        assert Pod == pod_type

    with patch(
        "podpointclient.client.PodPointClient.async_set_charge_mode_manual"
    ) as manual_mode_func:
        await hass.services.async_call(
            SWITCH,
            SERVICE_TURN_OFF,
            service_data={ATTR_ENTITY_ID: "switch.psl_123456_smart_charging"},
            blocking=True,
        )
        assert manual_mode_func.called

        pod_type = type(manual_mode_func.call_args.args[0])
        assert Pod == pod_type


@pytest.mark.asyncio
@pytest.mark.enable_socket
@pytest.mark.parametrize("service", [SERVICE_TURN_ON, SERVICE_TURN_OFF])
async def test_allow_charging_switch_rejected(hass, bypass_get_data, service):
    """A rejected schedule update is raised to the caller"""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data
    with patch(
        "podpointclient.client.PodPointClient.async_set_schedule", return_value=False
    ), patch.object(coordinator, "async_command_sent") as command_sent, pytest.raises(
        HomeAssistantError
    ):
        await hass.services.async_call(
            SWITCH,
            service,
            service_data={ATTR_ENTITY_ID: "switch.psl_123456_charging_allowed"},
            blocking=True,
        )
    command_sent.assert_awaited_once_with(coordinator.data[0])
