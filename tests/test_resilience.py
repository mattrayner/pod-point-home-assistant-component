"""Test that one failing request does not take everything else with it."""

from datetime import timedelta
import logging
from unittest.mock import AsyncMock, patch

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    ApiTimeoutError,
    AuthError,
)
from podpointclient.factories import PodFactory, UserFactory
from podpointclient.smart_charging import SmartCharging
import pytest

from custom_components.pod_point import ABSENCES

from .fixtures import POD_COMPLETE_FIXTURE, USER_COMPLETE_FIXTURE
from .test_coordinator import subject
from .test_quality import CLIENT, set_up
from .test_regressions import charge, ids, refreshed

FIRST_LOAD_OPTIONAL = [
    "async_get_user",
    "async_get_firmware",
    "async_get_connectivity_status",
]
OPTIONAL = FIRST_LOAD_OPTIONAL + ["async_get_smart_charging"]
POD_HOME = ["async_get_charger_charge_overrides", "async_get_manual_schedules"]
STATUS = "sensor.psl_123456_status"


def failing(name, error=None):
    return patch(f"{CLIENT}.{name}", side_effect=error or ApiConnectionError("boom"))


def messages(caplog, level):
    return [record.getMessage() for record in caplog.records if record.levelno == level]


@pytest.mark.parametrize("name", FIRST_LOAD_OPTIONAL)
async def test_first_load_survives_a_failing_request(hass, bypass_get_data, name):
    with failing(name):
        coordinator = (await set_up(hass)).runtime_data

    assert coordinator.last_update_success
    assert hass.states.get(STATUS).state != STATE_UNAVAILABLE


@pytest.mark.parametrize("name", OPTIONAL + ["async_get_charges"])
async def test_previous_values_are_kept(hass, bypass_get_data, caplog, name):
    coordinator = (await set_up(hass)).runtime_data
    before = coordinator.data[0]
    user = coordinator.user
    caplog.clear()
    caplog.set_level(logging.INFO)

    with failing(name, APIError("secret", status=404)):
        for _ in range(2):
            coordinator.firmware_refresh = 1
            await coordinator.async_refresh()
            assert coordinator.last_update_success

        after = coordinator.data[0]
        assert coordinator.user is user
        assert after.firmware is before.firmware
        assert after.connectivity_status is before.connectivity_status
        assert after.charging_state == before.charging_state
        assert after.total_kwh == before.total_kwh > 0
        assert after.last_charge_cost == before.last_charge_cost
        # Once, however many polls it goes on for
        warnings = messages(caplog, logging.WARNING)
        assert len(warnings) == 1
        assert "secret" not in warnings[0]

    coordinator.firmware_refresh = 1
    await coordinator.async_refresh()
    assert [m for m in messages(caplog, logging.INFO) if "recovered" in m]


@pytest.mark.parametrize("name", POD_HOME)
async def test_pod_home_values_are_kept(hass, bypass_get_data, name):
    override, schedules = object(), [object()]
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ), patch(f"{CLIENT}.{POD_HOME[0]}", return_value=None), patch(
        f"{CLIENT}.{POD_HOME[1]}", return_value=[]
    ):
        coordinator = (await set_up(hass)).runtime_data
        coordinator.data[0].charge_override = override
        coordinator.data[0].manual_schedules = schedules

        with failing(name), patch.object(coordinator, "async_update_listeners"):
            await coordinator.async_refresh()

    assert coordinator.last_update_success
    pod = coordinator.data[0]
    if name == POD_HOME[0]:
        assert pod.charge_override is override
    else:
        assert pod.manual_schedules is schedules


async def test_kept_values_stay_with_their_pod(hass, bypass_get_data):
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    coordinator = await subject(hass)
    coordinator.api.async_get_all_pods = AsyncMock(
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE, other]}
        )
    )
    await coordinator.async_refresh()
    coordinator.data[0].charging_state = "charging"
    coordinator.data[1].charging_state = "suspended-ev"

    with failing("async_get_connectivity_status"):
        await coordinator.async_refresh()

    assert [pod.charging_state for pod in coordinator.data] == [
        "charging",
        "suspended-ev",
    ]


@pytest.mark.parametrize("name", OPTIONAL + ["async_get_charges"])
@pytest.mark.parametrize("error", [ApiServerError(429, "x"), ApiServerError(403, "x")])
async def test_blocks_stop_the_poll_and_keep_its_values(
    hass, bypass_get_data, name, error
):
    coordinator = (await set_up(hass)).runtime_data
    before = coordinator.data

    with failing(name, error):
        coordinator.firmware_refresh = 1
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.data is before


def later(minutes):
    return patch(
        "custom_components.pod_point.coordinator.dt_util.utcnow",
        return_value=dt_util.utcnow() + timedelta(minutes=minutes),
    )


@pytest.mark.parametrize("status", [403, 429])
async def test_a_block_only_makes_entities_unavailable_after_15_minutes(
    hass, bypass_get_data, caplog, status
):
    coordinator = (await set_up(hass)).runtime_data
    before = hass.states.get(STATUS).state
    assert before != STATE_UNAVAILABLE
    caplog.clear()
    caplog.set_level(logging.INFO)

    with failing("async_get_all_pods", ApiServerError(status, "secret")):
        for minutes in (0, 5, 10, 14.9):
            with later(minutes):
                await coordinator.async_refresh()
            assert hass.states.get(STATUS).state == before
        # Once, however many polls it goes on for
        limiting = [m for m in messages(caplog, logging.INFO) if "limiting" in m]
        assert len(limiting) == 1
        assert "secret" not in limiting[0]

        with later(15.1):
            await coordinator.async_refresh()
        assert hass.states.get(STATUS).state == STATE_UNAVAILABLE

    await coordinator.async_refresh()
    assert hass.states.get(STATUS).state == before


async def test_each_block_has_its_own_15_minutes(hass, bypass_get_data, caplog):
    coordinator = (await set_up(hass)).runtime_data
    caplog.set_level(logging.INFO)

    for minutes in (0, 20):
        with later(minutes):
            with failing("async_get_all_pods", ApiServerError(403, "x")):
                await coordinator.async_refresh()
            assert coordinator.last_update_success
            await coordinator.async_refresh()

    accepted = [m for m in messages(caplog, logging.INFO) if "accepting" in m]
    assert len(accepted) == 2


async def test_a_block_does_not_bring_back_unavailable_entities(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data

    for error in (ApiConnectionError("x"), ApiServerError(403, "x")):
        with failing("async_get_all_pods", error):
            await coordinator.async_refresh()
        assert hass.states.get(STATUS).state == STATE_UNAVAILABLE


async def test_no_requests_until_pod_point_said_to_retry(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data

    with failing(
        "async_get_all_pods", ApiServerError(429, "x", retry_after=600.0)
    ) as pods:
        for minutes in (0, 5, 9):
            with later(minutes):
                await coordinator.async_refresh()
        assert pods.call_count == 1
        with later(10.1):
            await coordinator.async_refresh()
        assert pods.call_count == 2


@pytest.mark.parametrize("name", OPTIONAL + ["async_get_charges"])
async def test_auth_errors_still_fail_the_poll(hass, bypass_get_data, name):
    error = AuthError(401, "x")
    coordinator = (await set_up(hass)).runtime_data

    with failing(name, error):
        coordinator.firmware_refresh = 1
        await coordinator.async_refresh()

    assert not coordinator.last_update_success


async def test_first_load_without_charges_fails(hass, bypass_get_data):
    coordinator = await subject(hass)

    with failing("async_get_all_charges"):
        await coordinator.async_refresh()

    assert not coordinator.last_update_success


async def test_firmware_is_not_retried_every_poll(hass, bypass_get_data):
    with failing("async_get_firmware") as firmware:
        coordinator = (await set_up(hass)).runtime_data
        await coordinator.async_refresh()

    assert firmware.call_count == 1


async def test_slow_requests(hass, bypass_get_data):
    """The account and smart charging status are only fetched now and then"""
    account = UserFactory().build_user(USER_COMPLETE_FIXTURE)
    with patch(f"{CLIENT}.async_get_user", return_value=account) as user, patch(
        f"{CLIENT}.async_get_smart_charging", return_value=None
    ) as status:
        coordinator = (await set_up(hass)).runtime_data
        for _ in range(4):
            await coordinator.async_refresh()
        assert (user.call_count, status.call_count) == (1, 2)

        await coordinator.async_refresh()
        assert (user.call_count, status.call_count) == (2, 3)

    user.assert_called_with(includes=["account"])


async def test_first_load_without_smart_charging_is_retried(hass, bypass_get_data):
    """The entities depend on it, so a guess would create the wrong ones"""
    with failing("async_get_smart_charging"):
        entry = await set_up(hass)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.states.get("switch.psl_123456_charging_allowed") is None


async def test_pod_home_is_checked_every_poll(hass, bypass_get_data):
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ) as status:
        coordinator = (await set_up(hass)).runtime_data

        # One reply saying it is not Pod Home changes nothing
        status.return_value = None
        await coordinator.async_refresh()
        assert coordinator.data[0].smart_charging_status == "INACTIVE"

        status.return_value = SmartCharging({"status": "INACTIVE"})
        await coordinator.async_refresh()
        status.return_value = None
        await coordinator.async_refresh()
        assert coordinator.data[0].smart_charging_status == "INACTIVE"

        await coordinator.async_refresh()
        assert coordinator.data[0].smart_charging_status is None

        await coordinator.async_refresh()
        assert status.call_count == 6


@pytest.mark.parametrize(
    "retry_after,expected", [(1800.0, 1800.0), (1.0, None), (None, None)]
)
async def test_retry_after(hass, bypass_get_data, retry_after, expected):
    coordinator = (await set_up(hass)).runtime_data
    assert coordinator.update_interval == timedelta(seconds=300)

    with failing(
        "async_get_all_pods", ApiServerError(503, "x", retry_after=retry_after)
    ):
        await coordinator.async_refresh()

    assert coordinator.last_exception.retry_after == expected


@pytest.mark.parametrize("retry_after,wait", [(3600.0, 60), (1e300, 24 * 60)])
@pytest.mark.parametrize("still_blocked", [True, False])
async def test_values_are_kept_for_as_long_as_pod_point_ask(
    hass, bypass_get_data, retry_after, wait, still_blocked
):
    coordinator = (await set_up(hass)).runtime_data
    before = hass.states.get(STATUS).state
    error = ApiServerError(429, "x", retry_after=retry_after)

    with failing("async_get_all_pods", error) as pods:
        for minutes in (0, 5, 16, wait - 1):
            with later(minutes):
                await coordinator.async_refresh()
            assert hass.states.get(STATUS).state == before
        assert pods.call_count == 1

        if still_blocked:
            with later(wait + 1):
                await coordinator.async_refresh()
            assert pods.call_count == 2
            assert hass.states.get(STATUS).state == STATE_UNAVAILABLE
            return

    with later(wait + 1):
        await coordinator.async_refresh()
    assert hass.states.get(STATUS).state == before
    assert coordinator._blocked_since is None


async def test_retry_after_before_the_first_success(hass, bypass_get_data):
    coordinator = await subject(hass)

    with failing("async_get_all_pods", ApiServerError(429, "x", retry_after=1.0)):
        await coordinator.async_refresh()

    assert coordinator.last_exception.retry_after == 1.0


async def test_timeout_reason(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data

    with failing("async_get_all_pods", ApiTimeoutError("x")):
        await coordinator.async_refresh()

    assert coordinator.last_exception.translation_placeholders == {
        "reason": "timed out"
    }


async def test_charges_loaded_with_history(hass, bypass_get_data):
    assert (await set_up(hass)).runtime_data.charges_loaded is True


async def test_charges_loaded_after_two_empty_histories(hass, bypass_get_data):
    with patch(f"{CLIENT}.async_get_all_charges", return_value=[]):
        coordinator = await subject(hass)
        await coordinator.async_refresh()
        assert coordinator.charges_loaded is False

        await coordinator.async_refresh()
        assert coordinator.charges_loaded is True


async def test_empty_histories_must_be_consecutive(hass, bypass_get_data):
    with patch(f"{CLIENT}.async_get_all_charges", return_value=[]) as history:
        coordinator = await subject(hass)
        await coordinator.async_refresh()
        history.side_effect = ApiConnectionError("boom")
        await coordinator.async_refresh()
        history.side_effect = None
        await coordinator.async_refresh()

    assert coordinator.charges_loaded is False


async def test_open_charge_on_a_removed_pod_is_not_chased(hass, bypass_get_data):
    gone = charge(1, ended=False)
    gone.pod.id = 1
    coordinator = await refreshed(hass, [charge(3), charge(2), gone])
    coordinator.api.async_get_charges = AsyncMock(return_value=[charge(3)])

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 1
    assert ids(coordinator) == [3, 2, 1]


async def test_stuck_open_charge_is_not_chased(hass, bypass_get_data):
    history = [charge(i, home=False) for i in (5, 4, 3, 2)]
    coordinator = await refreshed(hass, history + [charge(1, ended=False)])
    coordinator.api.async_get_charges = AsyncMock(return_value=[history[0]])

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 1
    coordinator.api.async_get_all_charges.assert_not_awaited()


async def test_absences_are_counted_once_per_poll(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    coordinator.missing_pod_ids = {99}
    coordinator.uncounted_response = True

    for _ in range(5):
        coordinator.async_update_listeners()

    assert hass.data[ABSENCES]["test"] == {"pod_99": 1}


async def test_recent_charges(hass, bypass_get_data):
    """The newest three from anywhere, merged by id and kept if a fetch fails"""
    history = [charge(3, home=False), charge(2), charge(1)]
    coordinator = await subject(hass)
    assert coordinator.recent_charges == []
    coordinator = await refreshed(hass, history)
    assert coordinator.recent_charges == history

    updated, newest = charge(3, home=False), charge(4, home=False)
    coordinator.api.async_get_charges = AsyncMock(return_value=[newest, updated])
    await coordinator.async_refresh()
    assert coordinator.recent_charges == [newest, updated, history[1]]

    coordinator.api.async_get_charges.side_effect = ApiConnectionError("boom")
    await coordinator.async_refresh()
    assert coordinator.recent_charges == [newest, updated, history[1]]


async def test_offering_energy_comes_from_connectivity(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    pod = coordinator.data[0]

    assert pod.offering_energy is pod.connectivity_status.offering_energy
    assert pod.offering_energy is not None


async def test_balance_is_added_once_the_account_is_available(hass, bypass_get_data):
    with failing("async_get_user"):
        coordinator = (await set_up(hass)).runtime_data
    assert hass.states.get("sensor.pod_point_balance") is None

    for _ in range(2):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert hass.states.get("sensor.pod_point_balance").state == "1.73"

    # The listener has already been removed by the time of the unload
    entry = hass.config_entries.async_get_entry("test")
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get("sensor.pod_point_balance").state == "1.73"


async def test_current_charge_with_three_newer_is_still_followed(hass, bypass_get_data):
    current = charge(1, ended=False)
    current.starts_at = dt_util.utcnow() - timedelta(days=6)
    history = [charge(i, home=False) for i in (4, 3, 2)] + [current]
    coordinator = await refreshed(hass, history)
    coordinator.api.async_get_charges = AsyncMock(side_effect=[history[:3], [current]])

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 2


async def test_a_charge_taken_to_be_stuck_is_checked_daily(hass, bypass_get_data):
    long_charge = charge(1, ended=False)
    long_charge.starts_at = dt_util.utcnow() - timedelta(days=8)
    newer = [charge(i, home=False) for i in (4, 3, 2)]
    coordinator = await refreshed(hass, newer + [long_charge])
    coordinator.api.async_get_charges = AsyncMock(return_value=newer)
    full = coordinator.api.async_get_all_charges = AsyncMock(
        return_value=newer + [charge(1)]
    )

    await coordinator.async_refresh()
    full.assert_not_awaited()
    assert coordinator.home_charges[0].ends_at is None

    coordinator._full_history_at -= timedelta(days=1)
    for _ in range(2):
        await coordinator.async_refresh()
    full.assert_awaited_once()
    assert coordinator.home_charges[0].ends_at is not None


async def test_a_failed_daily_check_does_not_stop_new_charges(hass, bypass_get_data):
    long_charge = charge(1, ended=False)
    long_charge.starts_at = dt_util.utcnow() - timedelta(days=8)
    newer = [charge(i, home=False) for i in (4, 3, 2)]
    coordinator = await refreshed(hass, newer + [long_charge])
    coordinator.api.async_get_charges = AsyncMock(return_value=[charge(5)] + newer)
    full = coordinator.api.async_get_all_charges = AsyncMock(
        side_effect=ApiConnectionError("too slow")
    )

    coordinator._full_history_at -= timedelta(days=1)
    for _ in range(3):
        await coordinator.async_refresh()

    full.assert_awaited_once()
    assert 5 in [each.id for each in coordinator.home_charges]


async def test_costs_are_unknown_until_the_account_is_loaded(hass, bypass_get_data):
    hass.config.currency = "NOK"
    entities = [
        "sensor.psl_123456_total_cost",
        "sensor.psl_123456_last_completed_charge_cost",
    ]
    with failing("async_get_user"):
        coordinator = (await set_up(hass)).runtime_data
    for entity_id in entities:
        state = hass.states.get(entity_id)
        assert state.state == STATE_UNKNOWN
        assert state.attributes["formatted"] is None

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    for entity_id in entities:
        state = hass.states.get(entity_id)
        assert state.state != STATE_UNKNOWN
        assert state.attributes["unit_of_measurement"] == "GBP"


async def test_account_without_a_currency(hass, bypass_get_data):
    hass.config.currency = "NOK"
    account = UserFactory().build_user(USER_COMPLETE_FIXTURE)
    account.account.currency = None
    with patch(f"{CLIENT}.async_get_user", return_value=account):
        await set_up(hass)

    state = hass.states.get("sensor.psl_123456_total_cost")
    assert state.state != STATE_UNKNOWN
    assert state.attributes["unit_of_measurement"] == "NOK"


@pytest.mark.parametrize("error", [aiohttp.ClientError("boom"), TimeoutError("boom")])
async def test_optional_catches_unwrapped_client_and_timeout_errors(
    hass, bypass_get_data, error
):
    """__async_optional handles unwrapped aiohttp.ClientError and TimeoutError."""
    coordinator = (await set_up(hass)).runtime_data
    before = coordinator.data[0].connectivity_status

    with failing("async_get_connectivity_status", error):
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.data[0].connectivity_status is before
