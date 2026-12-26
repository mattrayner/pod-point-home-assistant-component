"""Test what happens around commands sent to Pod Point."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    ApiTimeoutError,
    AuthError,
    ChargeOverrideValidationError,
    SignInError,
)
from podpointclient.factories import PodFactory
from podpointclient.smart_charging import SmartCharging
import pytest
import voluptuous as vol

from custom_components.pod_point.const import (
    DOMAIN,
    SERVICE_CHARGE_NOW,
    SERVICE_STOP_CHARGE_NOW,
)
from custom_components.pod_point.switch import PodPointChargeModeSwitch

from .fixtures import POD_COMPLETE_FIXTURE
from .ha import async_fire_time_changed
from .test_quality import CLIENT, set_up

UTCNOW = "custom_components.pod_point.coordinator.dt_util.utcnow"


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
        # An earlier request of the same command may have been
        (SignInError(404), 1),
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

        coordinator.async_refresh = AsyncMock()
        await coordinator.async_command_sent(coordinator.data[1])
        states = [
            PodPointChargeModeSwitch(coordinator, entry, index).extra_attrs["state"]
            for index in (0, 1)
        ]

    coordinator.async_refresh.assert_awaited_once()
    assert states[0] != "pending"
    assert states[1] == "pending"


async def test_commands_in_quick_succession_are_all_sent(hass, bypass_get_data):
    """Each entity must be up to date by the time the next command is checked"""
    status = "ACTIVE"
    sent = []

    async def smart_off(*args, **kwargs):
        nonlocal status
        status = "INACTIVE"
        sent.append("smart off")
        return True

    async def always_on(*args, **kwargs):
        sent.append("always on")
        return True

    async def stop(*args, **kwargs):
        sent.append("stop")
        return True

    async def get_status(*args, **kwargs):
        return SmartCharging({"status": status})

    with patch(f"{CLIENT}.async_get_smart_charging", new=get_status), patch(
        f"{CLIENT}.async_delete_charge_override", new=stop
    ), patch(f"{CLIENT}.async_set_charge_mode_manual", new=smart_off), patch(
        f"{CLIENT}.async_set_basic_charge_mode_always_on", new=always_on
    ):
        await set_up(hass)
        await hass.services.async_call(
            DOMAIN, SERVICE_STOP_CHARGE_NOW, {"config_entry_id": "test"}, blocking=True
        )
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": "switch.psl_123456_smart_charging"},
            blocking=True,
        )
        await hass.services.async_call(
            "select",
            "select_option",
            {
                "entity_id": "select.psl_123456_basic_charging_mode",
                "option": "always_on",
            },
            blocking=True,
        )

    assert sent == ["stop", "smart off", "always on"]


async def test_checks_after_commands_do_not_count_as_absences(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data

    coordinator.uncounted_response = False
    with patch.object(coordinator, "async_update_listeners"):
        await coordinator.async_command_sent(coordinator.data[0])
        assert coordinator.uncounted_response is False
        await coordinator.async_refresh()
        assert coordinator.uncounted_response is True


SMART = "switch.psl_123456_smart_charging"


async def test_stopping_a_script_does_not_stop_the_check(hass, bypass_get_data):
    """A restarted script is cancelled while it waits for its first command"""
    coordinator = (await set_up(hass)).runtime_data
    started, release = asyncio.Event(), asyncio.Event()
    pods = coordinator.api.async_get_all_pods

    async def slow_pods(*args, **kwargs):
        started.set()
        await release.wait()
        return await pods(*args, **kwargs)

    async def turn(service):
        await hass.services.async_call(
            "switch", service, {"entity_id": SMART}, blocking=True
        )

    with patch(f"{CLIENT}.async_set_charge_mode_manual", return_value=True), patch(
        f"{CLIENT}.async_set_charge_mode_smart", return_value=True
    ) as smart:
        with patch.object(coordinator.api, "async_get_all_pods", new=slow_pods):
            script = hass.async_create_task(turn("turn_off"))
            await started.wait()
            script.cancel()
            with pytest.raises(asyncio.CancelledError):
                await script
            assert coordinator.last_update_success
            release.set()
            await hass.async_block_till_done()
        await turn("turn_on")

    assert coordinator.last_update_success
    smart.assert_awaited_once()


async def test_parallel_checks_do_not_count_as_absences(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    coordinator.uncounted_response = False
    counted = []

    with patch.object(
        coordinator,
        "async_update_listeners",
        side_effect=lambda: counted.append(coordinator.uncounted_response),
    ):
        pod = coordinator.data[0]
        await asyncio.gather(*(coordinator.async_command_sent(pod) for _ in range(4)))

    assert counted and not any(counted)


async def test_pod_lost_between_commands_is_not_sent_one(hass, bypass_get_data):
    """Home Assistant checks both switches before the first command is sent"""
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    pods = [POD_COMPLETE_FIXTURE, other]
    sent = []

    async def get_pods(*args, **kwargs):
        return PodFactory().build_pods({"pods": pods})

    async def manual(client, pod):
        sent.append(pod.ppid)
        pods[:] = [each for each in pods if each["ppid"] == pod.ppid]
        return True

    with patch(f"{CLIENT}.async_get_all_pods", new=get_pods), patch(
        f"{CLIENT}.async_set_charge_mode_manual", new=manual
    ):
        await set_up(hass)
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(
                "switch",
                "turn_off",
                {"entity_id": [SMART, "switch.psl_2_smart_charging"]},
                blocking=True,
            )

    assert error.value.translation_key == "pod_missing"
    assert len(sent) == 1


EVERY_POLL = [
    "async_get_all_pods",
    "async_get_smart_charging",
    "async_get_charger_charge_overrides",
]
FULL_POLL = [
    "async_get_connectivity_status",
    "async_get_manual_schedules",
    "async_get_charges",
]


async def test_checks_after_commands_are_light(hass, bypass_get_data, freezer):
    """Pod Point block accounts which send too many requests"""
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ), patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        ),
    ):
        coordinator = (await set_up(hass)).runtime_data
        before = coordinator.data[0]
        api = coordinator.api

        async def requests(check):
            names = EVERY_POLL + FULL_POLL
            mocks = {name: Mock(wraps=getattr(api, name)) for name in names}
            with patch.multiple(api, **mocks):
                await check()
            return [name for name in names if mocks[name].call_count]

        async def command():
            await coordinator.async_command_sent(coordinator.data[0])

        for _ in range(6):
            assert await requests(command) == EVERY_POLL
        after = coordinator.data[0]
        assert after is not before
        assert after.total_kwh == before.total_kwh > 0
        assert after.current_kwh == before.current_kwh
        assert after.last_charge_cost == before.last_charge_cost
        assert after.connectivity_status is before.connectivity_status
        assert after.manual_schedules is before.manual_schedules

        # An ordinary poll is always complete
        assert await requests(coordinator.async_refresh) == EVERY_POLL + FULL_POLL
        # So is a check once the rest is old, as commands postpone the next poll
        freezer.tick(timedelta(minutes=3))
        assert await requests(command) == EVERY_POLL + FULL_POLL
        assert await requests(command) == EVERY_POLL
        # Or if the last one failed
        coordinator.last_update_success = False
        assert await requests(command) == EVERY_POLL + FULL_POLL


async def test_stopping_a_script_during_its_command_checks_on_it(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    started = asyncio.Event()

    async def command():
        started.set()
        await asyncio.Event().wait()

    with patch.object(coordinator, "async_request_refresh") as refresh:
        script = hass.async_create_task(coordinator.async_send_command(command()))
        await started.wait()
        script.cancel()
        with pytest.raises(asyncio.CancelledError):
            await script
        await hass.async_block_till_done()

    refresh.assert_awaited_once()


async def test_account_deleted_during_a_check(hass, bypass_get_data, caplog):
    """The check carries on, but must not bring back a notice or ask for a sign in"""
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_pods(*args, **kwargs):
        started.set()
        await release.wait()
        raise AuthError(401, "expired")

    with patch.object(coordinator.api, "async_get_all_pods", new=slow_pods):
        check = hass.async_create_task(
            coordinator.async_command_sent(coordinator.data[0])
        )
        await started.wait()
        await hass.config_entries.async_remove(entry.entry_id)
        release.set()
        await check

    assert "UnknownEntry" not in caplog.text
    firmware = Mock(update_available=True)
    process = "_PodPointDataUpdateCoordinator__process_repair_notification"
    getattr(coordinator, process)(hass, firmware, coordinator.data[0])
    assert not ir.async_get(hass).issues


@pytest.mark.parametrize(
    "hours",
    [
        1.5,
        0.5,
        "1.5",
        "24.00000000000000001",
        10**400,
        float("inf"),
        float("-inf"),
        float("nan"),
        "inf",
        "nan",
        "1e10000",
        "1e999999999",
        "soon",
        None,
        True,
        False,
    ],
)
async def test_charge_now_refuses_what_is_not_a_whole_number(
    hass, bypass_get_data, hours
):
    await set_up(hass)
    with patch(f"{CLIENT}.async_set_charge_override") as sent:
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_CHARGE_NOW,
                {"config_entry_id": "test", "hours": hours},
                blocking=True,
            )
    sent.assert_not_called()


@pytest.mark.parametrize("hours", [1, 1.0, "1"])
async def test_charge_now_accepts_whole_numbers(hass, bypass_get_data, hours):
    await set_up(hass)
    with patch(f"{CLIENT}.async_set_charge_override") as sent:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_CHARGE_NOW,
            {"config_entry_id": "test", "hours": hours},
            blocking=True,
        )
    assert sent.call_args.kwargs["hours"] == 1


async def test_auth_error_on_command_respects_shutdown(hass, bypass_get_data):
    """AuthError starts reauth only if the coordinator has not shut down."""
    entry = await set_up(hass)
    coordinator = entry.runtime_data

    async def fail():
        raise AuthError(401, "expired")

    with patch.object(entry, "async_start_reauth") as reauth:
        with pytest.raises(HomeAssistantError):
            await coordinator.async_send_command(fail())
        reauth.assert_called_once_with(hass)

        reauth.reset_mock()
        await coordinator.async_shutdown()
        with pytest.raises(HomeAssistantError):
            await coordinator.async_send_command(fail())
        reauth.assert_not_called()


async def test_manual_refresh_behind_command_check_does_not_downgrade(
    hass, bypass_get_data
):
    """A manual refresh waiting behind a command check still performs a full poll."""
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ), patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        ),
    ):
        coordinator = (await set_up(hass)).runtime_data
        api = coordinator.api
        started, release = asyncio.Event(), asyncio.Event()
        original_get_pods = api.async_get_all_pods
        call_count = 0

        async def gated_pods(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                started.set()
                await release.wait()
            return await original_get_pods(*args, **kwargs)

        with patch.object(api, "async_get_all_pods", new=gated_pods), patch.object(
            api,
            "async_get_connectivity_status",
            wraps=api.async_get_connectivity_status,
        ) as connectivity, patch.object(
            api, "async_get_charges", wraps=api.async_get_charges
        ) as charges:
            cmd_task = hass.async_create_task(
                coordinator.async_command_sent(coordinator.data[0])
            )
            await started.wait()
            manual_task = hass.async_create_task(coordinator.async_refresh())
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(cmd_task, manual_task)

        # Command check was quick (0 connectivity/charges), manual refresh was full (1 each)
        assert connectivity.call_count == 1
        assert charges.call_count == 1


async def test_only_the_check_itself_is_light(hass, bypass_get_data, freezer):
    """Tasks and timers started by a check do not inherit command-check status."""
    coordinator = (await set_up(hass)).runtime_data
    light = []
    update = coordinator._async_update_data

    async def spy():
        task = asyncio.current_task()
        light.append(task is not None and task in coordinator._command_check_tasks)
        return await update()

    @callback
    def automation():
        if len(light) == 1:
            hass.async_create_task(coordinator.async_refresh())

    coordinator.async_add_listener(automation)
    with patch.object(coordinator, "_async_update_data", new=spy):
        await coordinator.async_command_sent(coordinator.data[0])
        await hass.async_block_till_done()
        assert light == [True, False]

        await coordinator.async_command_sent(coordinator.data[0])
        freezer.tick(timedelta(seconds=302))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)
        assert light == [True, False, True, False]


async def test_listener_and_timer_during_command_check_stay_full_polls(
    hass, bypass_get_data, freezer
):
    """A refresh triggered by a listener or timer scheduled during a check is a full poll."""
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ), patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        ),
    ):
        coordinator = (await set_up(hass)).runtime_data
        api = coordinator.api
        scheduled = False

        @callback
        def timer_refresh(_now):
            hass.async_create_task(coordinator.async_refresh())

        @callback
        def on_check():
            nonlocal scheduled
            if not scheduled:
                scheduled = True
                hass.async_create_task(coordinator.async_refresh())
                async_call_later(hass, 1, timer_refresh)

        coordinator.async_add_listener(on_check)
        with patch.object(
            api, "async_get_all_pods", wraps=api.async_get_all_pods
        ) as pods, patch.object(
            api,
            "async_get_connectivity_status",
            wraps=api.async_get_connectivity_status,
        ) as connectivity, patch.object(
            api, "async_get_charges", wraps=api.async_get_charges
        ) as charges:
            await coordinator.async_command_sent(coordinator.data[0])
            await hass.async_block_till_done()
            # Command check was light; listener refresh was full
            assert pods.call_count == 2
            assert connectivity.call_count == 1
            assert charges.call_count == 1

            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done(wait_background_tasks=True)
            # Timer refresh within update_interval/2 was also full
            assert pods.call_count == 3
            assert connectivity.call_count == 2
            assert charges.call_count == 2


async def test_a_blocked_command_says_to_try_again(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    send = AsyncMock(side_effect=ApiServerError(403, "secret"))

    # Without a time from Pod Point there is no telling if it is over, so each is sent
    for _ in range(2):
        with pytest.raises(HomeAssistantError, match="in a few minutes") as error:
            await coordinator.async_send_command(send())
        assert error.value.translation_key == "rate_limited"
        assert "secret" not in str(error.value)

    assert send.await_count == 2


async def test_a_blocked_command_says_when_to_try_again(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    now = dt_util.utcnow()
    blocked = ApiServerError(429, "x", retry_after=90.2)
    send = AsyncMock(side_effect=[blocked, True])

    with patch(f"{CLIENT}.async_get_all_pods") as pods, patch(UTCNOW) as utcnow:
        utcnow.return_value = now
        with pytest.raises(HomeAssistantError, match="in 91 seconds"):
            await coordinator.async_send_command(send())

        # Nothing is sent until then, by a command or a poll
        utcnow.return_value = now + timedelta(seconds=30)
        with pytest.raises(HomeAssistantError, match="in 61 seconds"):
            await coordinator.async_send_command(send())
        await coordinator.async_refresh()
        assert send.await_count == 1
        assert pods.call_count == 0
        assert coordinator.last_update_success

        utcnow.return_value = now + timedelta(seconds=91)
        assert await coordinator.async_send_command(send()) is True


async def test_a_blocked_command_does_not_bring_back_entities(hass, bypass_get_data):
    coordinator = (await set_up(hass)).runtime_data
    error = ApiServerError(429, "x", retry_after=90.0)

    with patch(f"{CLIENT}.async_get_all_pods", side_effect=ApiConnectionError("x")):
        await coordinator.async_refresh()
        with pytest.raises(HomeAssistantError, match="in 90 seconds"):
            await coordinator.async_send_command(AsyncMock(side_effect=error)())
        await coordinator.async_refresh()

    assert not coordinator.last_update_success
