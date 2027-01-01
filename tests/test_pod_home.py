"""Test Pod Home chargers, from the coordinator through to their entities."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from podpointclient.charge_override import ChargeOverride
from podpointclient.errors import ApiConnectionError
from podpointclient.factories import PodFactory
from podpointclient.schedule import Schedule, ScheduleStatus
from podpointclient.smart_charging import SmartCharging
import pytest
from .ha import async_fire_time_changed

from custom_components.pod_point.coordinator import saved_schedules_storage_key
from custom_components.pod_point.diagnostics import async_get_config_entry_diagnostics
from custom_components.pod_point.schedule import (
    blocking_schedules,
    deserialize_schedules,
    serialize_schedules,
)

from .fixtures import POD_COMPLETE_FIXTURE
from .test_quality import set_up

CLIENT = "podpointclient.client.PodPointClient"
SELECT = "select.psl_123456_basic_charging_mode"
SWITCH = "switch.psl_123456_smart_charging"
AVAILABLE = "binary_sensor.psl_123456_charging_available"
# A Wednesday, outside the schedule below
OUTSIDE = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
WINDOW_START = datetime(2026, 12, 24, 0, 30, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)

SCHEDULES = [
    Schedule(
        uid=f"private-{day}",
        start_day=day,
        start_time="00:30:00",
        end_day=day,
        end_time="04:30:00",
        status=ScheduleStatus(is_active=True),
    )
    for day in range(1, 8)
]
ALWAYS_ON = ChargeOverride(
    data={"ppid": "PSL-123456", "requested_at": "2026-12-23T12:00:00+00:00"}
)


@pytest.fixture(name="pod_home")
def pod_home_fixture(bypass_get_data, freezer):
    """A Pod Home charger with smart charging off, following a schedule."""
    freezer.move_to(OUTSIDE)
    with patch(
        f"{CLIENT}.async_get_smart_charging",
        return_value=SmartCharging({"status": "INACTIVE"}),
    ) as status, patch(
        f"{CLIENT}.async_get_charger_charge_overrides", return_value=None
    ) as override, patch(
        f"{CLIENT}.async_get_manual_schedules", return_value=SCHEDULES
    ):
        yield status, override


async def choose(hass, option):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": option},
        blocking=True,
    )


async def test_scheduled_entities_agree(hass, pod_home):
    await hass.config.async_set_time_zone("UTC")
    entry = await set_up(hass)
    entry.runtime_data.data[0].statuses[0].key_name = "available"
    entry.runtime_data.async_update_listeners()

    assert hass.states.get(AVAILABLE).state == "off"
    assert hass.states.get("sensor.psl_123456_status").state == "waiting-for-schedule"
    assert hass.states.get("sensor.psl_123456_charge_mode").state == "Scheduled"
    assert hass.states.get(SELECT).state == "scheduled"
    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get("switch.psl_123456_charging_allowed") is None
    schedule = hass.states.get("sensor.psl_123456_charge_schedule")
    assert schedule.state == "Daily 00:30–04:30"
    assert len(schedule.attributes["schedules"]) == 7
    for name, moment in (("from", WINDOW_START), ("to", WINDOW_END)):
        state = hass.states.get(f"sensor.psl_123456_charging_available_{name}")
        assert dt_util.parse_datetime(state.state) == moment


async def test_always_on_entities_agree(hass, pod_home):
    pod_home[1].return_value = ALWAYS_ON
    await set_up(hass)

    assert hass.states.get(AVAILABLE).state == "on"
    assert hass.states.get(AVAILABLE).attributes["source"] == "always_on"
    assert hass.states.get("sensor.psl_123456_charge_mode").state == "Manual"
    assert hass.states.get(SELECT).state == "always_on"


async def test_availability_changes_with_the_schedule(hass, pod_home, freezer):
    """Entities change on time, rather than at the next refresh."""
    await hass.config.async_set_time_zone("UTC")
    entry = await set_up(hass)
    coordinator = entry.runtime_data

    with patch.object(coordinator, "_async_refresh"):
        assert hass.states.get(AVAILABLE).state == "off"
        for moment, state in ((WINDOW_START, "on"), (WINDOW_END, "off")):
            freezer.move_to(moment + timedelta(seconds=1))
            async_fire_time_changed(hass, moment + timedelta(seconds=1))
            await hass.async_block_till_done()
            assert hass.states.get(AVAILABLE).state == state

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert coordinator._cancel_boundary is None


@pytest.mark.parametrize(
    "option,method",
    [
        ("always_on", "async_set_basic_charge_mode_always_on"),
        ("scheduled", "async_set_basic_charge_mode_scheduled"),
    ],
)
async def test_choosing_a_mode(hass, pod_home, option, method):
    await set_up(hass)

    with patch(f"{CLIENT}.{method}", return_value=True) as command:
        await choose(hass, option)
    command.assert_awaited_once()

    with patch(f"{CLIENT}.{method}", return_value=False), pytest.raises(
        HomeAssistantError
    ) as error:
        await choose(hass, option)
    assert error.value.translation_key == "charge_mode_rejected"


async def test_mode_cannot_be_chosen_during_smart_charging(hass, pod_home):
    pod_home[0].return_value = SmartCharging({"status": "ACTIVE"})
    entry = await set_up(hass)
    entity = hass.data["entity_components"]["select"].get_entity(SELECT)

    assert hass.states.get(SELECT).state == STATE_UNAVAILABLE
    assert hass.states.get(SWITCH).state == "on"
    with patch(
        f"{CLIENT}.async_set_basic_charge_mode_always_on", new=AsyncMock()
    ) as command:
        with pytest.raises(ServiceValidationError) as error:
            await entity.async_select_option("always_on")
        assert error.value.translation_key == "smart_charging_on"

        entry.runtime_data.data[0].smart_charging_status = "INACTIVE"
        entry.runtime_data.pods_unconfirmed = True
        with pytest.raises(ServiceValidationError) as error:
            await entity.async_select_option("always_on")
        assert error.value.translation_key == "pod_missing"
    command.assert_not_called()


async def test_smart_charging_is_not_waiting_for_a_schedule(hass, pod_home):
    pod_home[0].return_value = SmartCharging({"status": "ACTIVE"})
    entry = await set_up(hass)
    entry.runtime_data.data[0].statuses[0].key_name = "available"
    entry.runtime_data.async_update_listeners()

    assert hass.states.get("sensor.psl_123456_status").state == "available"
    assert hass.states.get(AVAILABLE).attributes["source"] == "smart_charging"


async def test_unrecognised_smart_charging_status(hass, pod_home):
    pod_home[0].return_value = SmartCharging({"status": "SOMETHING_NEW"})
    await set_up(hass)

    assert hass.states.get(SWITCH).state == STATE_UNKNOWN
    assert hass.states.get("sensor.psl_123456_charge_mode").state == STATE_UNKNOWN


async def test_moving_to_pod_home_reloads(hass, pod_home):
    pod_home[0].return_value = None
    entry = await set_up(hass)
    assert hass.states.get(SELECT) is None
    # The fixture shares one pod, so keep what was known about it before
    entry.runtime_data.pods = [type("Old", (), {"id": 12234, "is_pod_home": False})()]
    entry.runtime_data.pods[0].unit_id = 123456
    for name in ("price", "model", "unit_connectors", "firmware", "vehicle"):
        setattr(
            entry.runtime_data.pods[0], name, getattr(entry.runtime_data.data[0], name)
        )

    # Only checked now and then for a pod which was not Pod Home
    pod_home[0].return_value = SmartCharging({"status": "INACTIVE"})
    entry.runtime_data.firmware_refresh = 1
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(SELECT).state == "scheduled"


async def test_private_data_is_not_exposed(hass, pod_home):
    entry = await set_up(hass)

    for state in hass.states.async_all():
        text = str(state.as_dict())
        assert "123456789" not in text, state.entity_id
        assert "'uid'" not in text, state.entity_id

    pod = (await async_get_config_entry_diagnostics(hass, entry))["pods"][0]
    assert pod["smart_charging_status"] == "INACTIVE"
    assert len(pod["manual_schedules"]) == 7
    assert "private" not in str(pod)


@pytest.mark.parametrize(
    "request_name", ["async_get_charger_charge_overrides", "async_get_manual_schedules"]
)
async def test_setup_waits_for_the_schedule_and_override(hass, pod_home, request_name):
    """Without them, charging would look available when it is not."""
    with patch(f"{CLIENT}.{request_name}", side_effect=ApiConnectionError("offline")):
        entry = await set_up(hass)
        assert entry.state is ConfigEntryState.SETUP_RETRY

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert hass.states.get(AVAILABLE).state == "off"


async def test_leaving_pod_home_reloads(hass, pod_home):
    """Transitioning from Pod Home to non-Pod Home after two None replies reloads."""
    with patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        ),
    ):
        entry = await set_up(hass)
        assert hass.states.get(SELECT) is not None
        assert hass.states.get("switch.psl_123456_charging_allowed") is None

        pod_home[0].return_value = None
        # First None reply is treated as a possible glitch; no reload yet
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("switch.psl_123456_charging_allowed") is None

        # Second None reply confirms Pod Home is gone and schedules a reload
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(SELECT).state == STATE_UNAVAILABLE
        assert hass.states.get("switch.psl_123456_charging_allowed") is not None


@pytest.mark.parametrize("charges_loaded", [True, False])
async def test_commands_do_not_confirm_leaving_pod_home(hass, pod_home, charges_loaded):
    """Their checks are only seconds apart, so can all get the same mistaken reply"""
    with patch(
        f"{CLIENT}.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        ),
    ):
        coordinator = (await set_up(hass)).runtime_data
        pod_home[0].return_value = None
        await coordinator.async_refresh()
        for _ in range(3):
            # Without charges, as on a new account, the check is not a light one
            coordinator.charges_loaded = charges_loaded
            await coordinator.async_command_sent(coordinator.data[0])
        await hass.async_block_till_done()

        assert hass.states.get(SELECT).state != STATE_UNAVAILABLE
        assert hass.states.get("switch.psl_123456_charging_allowed") is None

        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("switch.psl_123456_charging_allowed") is not None


async def test_smart_charging_vehicle_preserved_until_two_nones(hass, pod_home):
    """A payload with status=None and vehicleLinks keeps the vehicle; two Nones clear it."""
    link = {"isPrimary": True, "vehicle": {"chargeState": {"batteryLevelPercent": 70}}}
    pod_home[0].return_value = SmartCharging(
        {"status": "INACTIVE", "vehicleLinks": [link]}
    )
    coordinator = (await set_up(hass)).runtime_data
    assert coordinator.data[0].vehicle is not None

    # Status None with vehicleLinks must not wipe pod.vehicle even across two replies
    pod_home[0].return_value = SmartCharging({"status": None, "vehicleLinks": [link]})
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data[0].vehicle is not None

    # Reset to a known Pod Home reply, then confirm two consecutive None replies clear it
    pod_home[0].return_value = SmartCharging(
        {"status": "INACTIVE", "vehicleLinks": [link]}
    )
    await coordinator.async_refresh()
    assert coordinator.data[0].vehicle is not None

    pod_home[0].return_value = None
    await coordinator.async_refresh()
    assert coordinator.data[0].smart_charging_status == "INACTIVE"
    assert coordinator.data[0].vehicle is not None

    await coordinator.async_refresh()
    assert coordinator.data[0].smart_charging_status is None
    assert coordinator.data[0].vehicle is None


@contextmanager
def _schedule_api(initial):
    state = {"schedules": list(initial), "gets": 0}

    async def get_schedules(*_args, **_kwargs):
        state["gets"] += 1
        return state["schedules"]

    async def set_schedules(_pod, schedules):
        state["schedules"] = list(schedules)
        return True

    with patch(
        f"{CLIENT}.async_get_manual_schedules", side_effect=get_schedules
    ) as get_mock, patch(
        f"{CLIENT}.async_set_schedules", side_effect=set_schedules
    ) as set_mock:
        yield state, get_mock, set_mock


async def test_blocked_schedule_entities_agree(hass, pod_home):
    with patch(
        f"{CLIENT}.async_get_manual_schedules", return_value=blocking_schedules()
    ):
        await set_up(hass)

    assert hass.states.get(SELECT).state == "off"
    assert hass.states.get(AVAILABLE).state == "off"
    assert hass.states.get("sensor.psl_123456_charge_schedule").state == "Blocked"


async def test_off_saves_reloads_and_restores_schedule(hass, pod_home, hass_storage):
    with _schedule_api(SCHEDULES) as (state, _get_mock, set_mock):
        entry = await set_up(hass)
        assert hass.states.get(SELECT).state == "scheduled"
        assert entry.runtime_data.charges_loaded is True
        gets_before = state["gets"]

        await choose(hass, "off")

        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == blocking_schedules()
        assert state["gets"] > gets_before
        assert hass.states.get(SELECT).state == "off"
        assert hass.states.get(AVAILABLE).state == "off"
        assert hass.states.get("sensor.psl_123456_charge_schedule").state == "Blocked"

        storage_key = saved_schedules_storage_key(entry.entry_id)
        assert hass_storage[storage_key]["data"]["PSL-123456"] == serialize_schedules(
            SCHEDULES
        )

        assert await hass.config_entries.async_reload(entry.entry_id)
        assert hass.states.get(SELECT).state == "off"

        set_mock.reset_mock()
        await choose(hass, "scheduled")

        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == deserialize_schedules(
            serialize_schedules(SCHEDULES)
        )
        assert hass.states.get(SELECT).state == "scheduled"
        assert hass_storage[storage_key]["data"] == {}
        assert (
            await entry.runtime_data.async_get_saved_schedules(
                entry.runtime_data.data[0]
            )
            is None
        )


async def test_always_on_to_off_clears_override_and_blocks(hass, pod_home):
    pod_home[1].return_value = ALWAYS_ON

    async def clear_override(_pod):
        pod_home[1].return_value = None
        return True

    with _schedule_api(SCHEDULES) as (_state, _get_mock, set_mock), patch(
        f"{CLIENT}.async_set_basic_charge_mode_scheduled", side_effect=clear_override
    ) as clear_mock:
        await set_up(hass)
        assert hass.states.get(SELECT).state == "always_on"

        await choose(hass, "off")

        clear_mock.assert_awaited_once()
        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == blocking_schedules()
        assert hass.states.get(SELECT).state == "off"


async def test_off_to_always_on_restores_schedule_and_sets_override(
    hass, pod_home, hass_storage
):
    async def set_always_on(_pod):
        pod_home[1].return_value = ALWAYS_ON
        return True

    with _schedule_api(SCHEDULES) as (_state, _get_mock, set_mock), patch(
        f"{CLIENT}.async_set_basic_charge_mode_always_on", side_effect=set_always_on
    ) as always_on_mock:
        entry = await set_up(hass)
        await choose(hass, "off")

        set_mock.reset_mock()
        await choose(hass, "always_on")

        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == deserialize_schedules(
            serialize_schedules(SCHEDULES)
        )
        always_on_mock.assert_awaited_once()
        assert hass_storage[saved_schedules_storage_key(entry.entry_id)]["data"] == {}
        assert hass.states.get(SELECT).state == "always_on"


async def test_all_inactive_schedule_round_trip(hass, pod_home, hass_storage):
    inactive = [
        Schedule(
            uid=f"inactive-{day}",
            start_day=day,
            start_time="00:00:00",
            end_day=day,
            end_time="00:00:00",
            status=ScheduleStatus(is_active=False),
        )
        for day in range(1, 8)
    ]
    with _schedule_api(inactive) as (_state, _get_mock, set_mock):
        entry = await set_up(hass)
        assert hass.states.get(SELECT).state == "scheduled"

        await choose(hass, "off")
        storage_key = saved_schedules_storage_key(entry.entry_id)
        assert hass_storage[storage_key]["data"]["PSL-123456"] == serialize_schedules(
            inactive
        )
        assert set_mock.await_args.args[1] == blocking_schedules()
        assert hass.states.get(SELECT).state == "off"

        set_mock.reset_mock()
        await choose(hass, "scheduled")
        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == deserialize_schedules(
            serialize_schedules(inactive)
        )
        assert hass_storage[storage_key]["data"] == {}
        assert hass.states.get(SELECT).state == "scheduled"


async def test_app_schedule_change_discards_stale_snapshot(
    hass, pod_home, hass_storage
):
    with _schedule_api(SCHEDULES) as (state, _get_mock, set_mock), patch(
        f"{CLIENT}.async_set_basic_charge_mode_scheduled", return_value=True
    ) as scheduled_mock:
        entry = await set_up(hass)
        await choose(hass, "off")
        storage_key = saved_schedules_storage_key(entry.entry_id)
        assert "PSL-123456" in hass_storage[storage_key]["data"]

        state["schedules"] = [
            Schedule(
                uid=f"app-{day}",
                start_day=day,
                start_time="01:00:00",
                end_day=day,
                end_time="05:00:00",
                status=ScheduleStatus(is_active=True),
            )
            for day in range(1, 8)
        ]
        await entry.runtime_data.async_refresh()

        set_mock.reset_mock()
        await choose(hass, "scheduled")

        set_mock.assert_not_awaited()
        scheduled_mock.assert_awaited_once()
        assert hass_storage[storage_key]["data"] == {}


async def test_off_when_already_blocked_keeps_original_snapshot(
    hass, pod_home, hass_storage
):
    with _schedule_api(SCHEDULES):
        entry = await set_up(hass)
        await choose(hass, "off")
        storage_key = saved_schedules_storage_key(entry.entry_id)
        expected = serialize_schedules(SCHEDULES)
        assert hass_storage[storage_key]["data"]["PSL-123456"] == expected

        await choose(hass, "off")
        assert hass_storage[storage_key]["data"]["PSL-123456"] == expected


async def test_schedule_rejected_preserves_snapshot_for_retry(
    hass, pod_home, hass_storage
):
    with _schedule_api(SCHEDULES) as (_state, _get_mock, set_mock):
        entry = await set_up(hass)
        storage_key = saved_schedules_storage_key(entry.entry_id)

        with patch(f"{CLIENT}.async_set_schedules", return_value=False):
            with pytest.raises(HomeAssistantError) as error:
                await choose(hass, "off")
            assert error.value.translation_key == "schedule_rejected"

        await choose(hass, "off")
        expected = serialize_schedules(SCHEDULES)
        assert hass_storage[storage_key]["data"]["PSL-123456"] == expected

        with patch(f"{CLIENT}.async_set_schedules", return_value=False):
            with pytest.raises(HomeAssistantError) as error:
                await choose(hass, "scheduled")
            assert error.value.translation_key == "schedule_rejected"
        assert hass_storage[storage_key]["data"]["PSL-123456"] == expected

        set_mock.reset_mock()
        await choose(hass, "scheduled")
        set_mock.assert_awaited_once()
        assert set_mock.await_args.args[1] == deserialize_schedules(expected)
        assert hass_storage[storage_key]["data"] == {}


async def test_config_entry_remove_clears_saved_schedules_store(
    hass, pod_home, hass_storage
):
    with _schedule_api(SCHEDULES):
        entry = await set_up(hass)
        await choose(hass, "off")
        storage_key = saved_schedules_storage_key(entry.entry_id)
        assert storage_key in hass_storage

        assert await hass.config_entries.async_remove(entry.entry_id)
        assert storage_key not in hass_storage
