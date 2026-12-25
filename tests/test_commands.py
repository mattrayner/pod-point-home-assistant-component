"""Test what happens around commands sent to Pod Point."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from homeassistant.exceptions import HomeAssistantError
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    ApiTimeoutError,
    ChargeOverrideValidationError,
)
from podpointclient.factories import PodFactory
import pytest

from custom_components.pod_point.const import DOMAIN, SERVICE_CHARGE_NOW
from custom_components.pod_point.switch import PodPointChargeModeSwitch

from .fixtures import POD_COMPLETE_FIXTURE
from .test_quality import CLIENT, set_up


async def charge_now(hass):
    await hass.services.async_call(
        DOMAIN,
        SERVICE_CHARGE_NOW,
        {"config_entry_id": "test", "hours": 1},
        blocking=True,
    )


@pytest.mark.parametrize(
    "raised,refreshes",
    [
        (ApiTimeoutError("x"), 1),
        (ApiConnectionError("x"), 1),
        (ApiServerError(502, "x"), 1),
        (APIError("x", status=200), 1),
        (APIError("x", status=400), 0),
        (ApiServerError(429, "x"), 0),
        (ApiServerError(403, "x"), 0),
        (ChargeOverrideValidationError(), 0),
    ],
)
async def test_refresh_when_a_change_may_have_been_made(
    hass, bypass_get_data, raised, refreshes
):
    coordinator = (await set_up(hass)).runtime_data

    async def command():
        raise raised

    with patch.object(coordinator, "async_request_refresh") as refresh:
        with pytest.raises(HomeAssistantError):
            await coordinator.async_send_command(command())

    assert refresh.await_count == refreshes


async def test_unconfirmed_charge_now_is_an_error(hass, bypass_get_data):
    await set_up(hass)

    with patch(f"{CLIENT}.async_set_charge_override", return_value=None):
        with pytest.raises(HomeAssistantError) as error:
            await charge_now(hass)

    assert error.value.translation_key == "charge_now_unconfirmed"


async def test_only_the_commanded_pod_is_pending(hass, bypass_get_data):
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    with patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE, other]}
        ),
    ):
        entry = await set_up(hass)
        coordinator = entry.runtime_data
        before = datetime.now(timezone.utc) - timedelta(minutes=5)
        for pod in coordinator.data:
            pod.last_message_at = before

        coordinator.async_request_refresh = AsyncMock()
        await coordinator.async_command_sent(coordinator.data[1])
        states = [
            PodPointChargeModeSwitch(coordinator, entry, index).extra_attrs["state"]
            for index in (0, 1)
        ]

    coordinator.async_request_refresh.assert_awaited_once()
    assert states[0] != "pending"
    assert states[1] == "pending"
