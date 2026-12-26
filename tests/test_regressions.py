"""Regression tests for coordinator, service and entity edge cases."""

import copy
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from podpointclient.factories import ChargeFactory, FirmwareFactory, PodFactory
from podpointclient.pod import Firmware
from podpointclient.schedule import Schedule, ScheduleStatus
import pytest
from .ha import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.pod_point.const import (
    CONF_REFRESH_TOKEN,
    CONF_HTTP_DEBUG,
    DOMAIN,
    SERVICE_STOP_CHARGE_NOW,
)
from custom_components.pod_point.entity import PodPointEntity
from custom_components.pod_point.services import (
    PodPointServiceException,
    handle_charge_now,
    handle_stop_charge_now,
)
from custom_components.pod_point.sensor import (
    PodPointAccountBalanceEntity,
    PodPointCurrentEnergySensor,
    PodPointSignalStrengthSensor,
)
from custom_components.pod_point.sensor import async_setup_entry as sensor_setup
from custom_components.pod_point.switch import PodPointChargeModeSwitch
from custom_components.pod_point.update import UPDATE_ENTITY_TYPES, PodUpdateEntity

from .const import MOCK_CONFIG
from .fixtures import (
    CHARGES_COMPLETE_FIXTURE,
    FIRMWARE_COMPLETE_FIXTURE,
    POD_COMPLETE_FIXTURE,
)
from .test_coordinator import subject, subject_with_data


@pytest.mark.parametrize("handler", [handle_charge_now, handle_stop_charge_now])
async def test_services_reject_multiple_pods(hass, handler):
    """Services ask for a pod to be chosen when there are several"""
    coordinator = Mock(pods=[Mock(), Mock()], missing_pod_ids=set())

    with pytest.raises(PodPointServiceException) as error:
        await handler(hass, coordinator, Mock(data={"hours": 1}))

    assert error.value.translation_key == "choose_pod"


async def test_charges_fetched_when_none_known(hass, bypass_get_data):
    """A pod with no charge history still picks up its first charge"""
    coordinator = await subject(hass)
    with patch(
        "podpointclient.client.PodPointClient.async_get_all_charges",
        return_value=[],
    ):
        await coordinator.async_refresh()

    await coordinator.async_refresh()

    assert len(coordinator.data[0].charges) == 9


async def test_removed_charge_falls_back_to_full_history(hass, bypass_get_data):
    """A known charge disappearing does not fail every refresh"""
    coordinator = await subject(hass)
    await coordinator.async_refresh()
    remaining = ChargeFactory().build_charges(CHARGES_COMPLETE_FIXTURE)[1:]

    # Fresh pods, as the real API returns, so charges do not accumulate on them
    coordinator.api.async_get_all_pods = AsyncMock(
        return_value=PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE]})
    )
    with patch(
        "podpointclient.client.PodPointClient.async_get_charges",
        side_effect=[remaining, []],
    ), patch(
        "podpointclient.client.PodPointClient.async_get_all_charges",
        return_value=remaining,
    ):
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert len(coordinator.data[0].charges) == 8


@pytest.mark.parametrize("count,reloads", [(2, 1), (0, 0)])
async def test_changed_pods(hass, bypass_get_data, count, reloads):
    """A changed set of pods keeps the old data and reloads if there are pods"""
    coordinator = await subject_with_data(hass)
    coordinator.config_entry = Mock(entry_id="test")
    old_pods = coordinator.data
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1}
    new_pods = PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE, other][:count]})
    coordinator.api.async_get_all_pods = AsyncMock(return_value=new_pods)

    with patch.object(
        hass.config_entries, "async_schedule_reload", MagicMock()
    ) as reload, pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    assert reload.call_count == reloads
    assert coordinator.pods is old_pods


async def test_unavailable_after_failed_update(hass, bypass_get_data):
    """Entities are unavailable after any failed update"""
    coordinator = await subject_with_data(hass)
    entity = PodPointSignalStrengthSensor(coordinator, Mock(), 0)
    coordinator.last_update_success = False

    assert entity.available is False


async def test_signal_strength_without_evses(hass, bypass_get_data):
    """An empty evses list does not break the sensor"""
    coordinator = await subject_with_data(hass)
    coordinator.data[0].connectivity_status = Mock(evses=[])

    assert PodPointSignalStrengthSensor(coordinator, Mock(), 0).native_value is None


async def test_update_entity_without_firmware(hass, bypass_get_data):
    """Missing firmware is reported as unknown"""
    coordinator = await subject_with_data(hass)
    entity = PodUpdateEntity(coordinator, UPDATE_ENTITY_TYPES, Mock(), 0)
    coordinator.data[0].firmware = None

    assert entity.installed_version is None
    assert entity.latest_version is None
    assert entity.release_notes() is None


async def test_added_pod_reloads_entry(hass, bypass_get_data):
    """Adding a pod reloads the entry, creating entities for it"""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    old_coordinator = entry.runtime_data

    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    with patch(
        "podpointclient.client.PodPointClient.async_get_all_pods",
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE, other]}
        ),
    ):
        await old_coordinator.async_refresh()
        await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator is not old_coordinator
    assert len(coordinator.data) == 2
    assert hass.states.get("switch.psl_2_charging_allowed") is not None


def charge(charge_id, ended=True, home=True):
    """Build a charge from the first fixture"""
    data = copy.deepcopy(CHARGES_COMPLETE_FIXTURE["charges"][1])
    data["id"] = charge_id
    data["location"]["home"] = home
    if not ended:
        data["ends_at"] = None
    return ChargeFactory().build_charges({"charges": [data]})[0]


async def refreshed(hass, history):
    """A coordinator which has loaded the given history"""
    coordinator = await subject(hass)
    coordinator.api.async_get_all_pods = AsyncMock(
        side_effect=lambda *args, **kwargs: PodFactory().build_pods(
            {"pods": [POD_COMPLETE_FIXTURE]}
        )
    )
    coordinator.api.async_get_all_charges = AsyncMock(return_value=history)
    await coordinator.async_refresh()
    coordinator.api.async_get_all_charges.reset_mock()
    return coordinator


def ids(coordinator):
    return [each.id for each in coordinator.home_charges]


@pytest.mark.parametrize("newest_is_home", [True, False])
async def test_incremental_fetch_keeps_history(hass, bypass_get_data, newest_is_home):
    """One page is enough, older charges survive and duplicates are dropped"""
    history = [charge(i, home=newest_is_home or i != 5) for i in (5, 4, 3, 2, 1)]
    coordinator = await refreshed(hass, history)
    coordinator.api.async_get_charges = AsyncMock(
        return_value=[charge(6), charge(6), history[0]]
    )

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 1
    coordinator.api.async_get_all_charges.assert_not_awaited()
    assert ids(coordinator) == [6] + [5] * newest_is_home + [4, 3, 2, 1]


async def test_incremental_fetch_reaches_open_charge(hass, bypass_get_data):
    """Paging continues until an in progress charge has been updated"""
    history = [charge(3, home=False), charge(2, home=False), charge(1, ended=False)]
    coordinator = await refreshed(hass, history)
    coordinator.api.async_get_charges = AsyncMock(
        side_effect=[[charge(3, home=False)], [charge(2, home=False)], [charge(1)]]
    )

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 3
    assert coordinator.home_charges[-1].ends_at is not None


async def test_page_cap(hass, bypass_get_data):
    """A missing charge stops paging at the cap"""
    coordinator = await refreshed(hass, [charge(1)])
    coordinator.api.async_get_charges = AsyncMock(return_value=[charge(9)])

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 10
    coordinator.api.async_get_all_charges.assert_awaited_once()


async def test_empty_response_keeps_history(hass, bypass_get_data):
    """An empty response does not wipe the totals"""
    coordinator = await refreshed(hass, [charge(2), charge(1)])
    coordinator.api.async_get_charges = AsyncMock(return_value=[])
    coordinator.api.async_get_all_charges.return_value = []

    await coordinator.async_refresh()

    assert ids(coordinator) == [2, 1]


async def test_first_pod_reloads_entry(hass, bypass_get_data):
    """An account which gains its first pod is reloaded"""
    coordinator = await subject(hass)
    coordinator.config_entry = Mock(entry_id="test")
    coordinator.data = []

    with patch.object(
        hass.config_entries, "async_schedule_reload", MagicMock()
    ) as reload, pytest.raises(UpdateFailed):
        await coordinator._async_update_data()

    reload.assert_called_once_with("test")


async def test_removed_pod(hass, bypass_get_data):
    """Going from two pods to one keeps the missing pod, rather than a KeyError"""
    coordinator = await subject_with_data(hass)
    coordinator.config_entry = Mock(entry_id="test")
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1}
    coordinator.pods = PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE, other]})

    with patch.object(
        hass.config_entries, "async_schedule_reload", MagicMock()
    ) as reload:
        pods = await coordinator._async_update_data()

    reload.assert_not_called()
    assert [pod.id for pod in pods] == [POD_COMPLETE_FIXTURE["id"], 1]
    assert coordinator.missing_pod_ids == {1}


@pytest.mark.parametrize("ended", [True, False])
async def test_current_energy_last_reset(hass, bypass_get_data, ended):
    """The reset moves to the end of a charge once it finishes"""
    coordinator = await subject_with_data(hass)
    last = charge(1, ended=ended)
    coordinator.data[0].charges = [last]

    expected = last.ends_at if ended else last.starts_at - timedelta(seconds=10)
    assert PodPointCurrentEnergySensor(coordinator, Mock(), 0).last_reset == expected


async def test_one_balance_and_repair_issue_per_pod(hass, bypass_get_data):
    """Two pods share a balance sensor but not firmware issues"""
    coordinator = await subject(hass)
    other = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
    coordinator.api.async_get_all_pods = AsyncMock(
        return_value=PodFactory().build_pods({"pods": [POD_COMPLETE_FIXTURE, other]})
    )
    firmware = FirmwareFactory().build_firmwares(FIRMWARE_COMPLETE_FIXTURE)
    firmware[0].update_status.is_update_available = True
    coordinator.api.async_get_firmware = AsyncMock(return_value=firmware)
    await coordinator.async_refresh()

    registry = ir.async_get(hass)
    for ppid in ("PSL-123456", "PSL-2"):
        assert registry.async_get_issue(DOMAIN, f"firmware_update_{ppid}")

    add = Mock()
    entry = Mock(entry_id="test", options={}, runtime_data=coordinator)
    await sensor_setup(hass, entry, add)
    balances = [
        each
        for each in add.call_args.args[0]
        if isinstance(each, PodPointAccountBalanceEntity)
    ]
    assert len(balances) == 1

    coordinator.last_update_success = False
    assert balances[0].available is False


@pytest.mark.parametrize("method", ["async_turn_on", "async_turn_off"])
async def test_rejected_charge_mode(hass, bypass_get_data, method):
    """An unconfirmed change refreshes and raises"""
    coordinator = await subject_with_data(hass)
    coordinator.async_refresh = AsyncMock()
    coordinator.api.async_set_charge_mode_smart = AsyncMock(return_value=False)
    coordinator.api.async_set_charge_mode_manual = AsyncMock(return_value=False)
    switch = PodPointChargeModeSwitch(coordinator, Mock(), 0)

    with pytest.raises(HomeAssistantError):
        await getattr(switch, method)()

    coordinator.async_refresh.assert_awaited_once()


async def test_rejected_stop_charge_now(hass):
    async def send(command):
        return await command

    coordinator = Mock(pods=[Mock()], missing_pod_ids=set(), async_send_command=send)
    coordinator.api.async_delete_charge_override = AsyncMock(return_value=False)

    with pytest.raises(PodPointServiceException):
        await handle_stop_charge_now(hass, coordinator, Mock(data={}))


async def test_stored_scan_interval_ignored(hass, bypass_get_data):
    """An interval saved by an earlier version loads fine and has no effect"""
    entry = MockConfigEntry(
        domain=DOMAIN, data=MOCK_CONFIG, options={"scan_interval": 30}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval == timedelta(seconds=300)

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert "scan_interval" not in flow["data_schema"]({})


async def test_schedules_use_pod_time_zone(hass, bypass_get_data, freezer):
    """07:30 in London is outside a window ending at 07:00, though UTC is 06:30"""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-07-06 06:30:00+00:00")
    coordinator = await subject_with_data(hass)
    coordinator.data[0].timezone = "Europe/London"
    entity = PodPointEntity(coordinator, Mock(), 0)
    coordinator.data[0].charge_schedules = [
        Schedule(day, "00:00:00", day, "07:00:00", ScheduleStatus(is_active=True))
        for day in range(1, 8)
    ]

    assert entity.charging_allowed is False


async def test_stale_open_charge_ignored(hass, bypass_get_data):
    """An old unfinished charge does not force deep paging"""
    coordinator = await refreshed(hass, [charge(2), charge(1, ended=False)])
    coordinator.api.async_get_charges = AsyncMock(return_value=[charge(2)])

    await coordinator.async_refresh()

    assert coordinator.api.async_get_charges.await_count == 1


async def test_failed_refresh_keeps_paging_anchor(hass, bypass_get_data):
    """Charges from a failed refresh are fetched again"""
    coordinator = await refreshed(hass, [charge(1)])
    broken = charge(3)
    broken.pod = None
    coordinator.api.async_get_charges = AsyncMock(side_effect=[[broken], [charge(1)]])

    await coordinator.async_refresh()

    assert coordinator.last_update_success is False
    assert coordinator._newest_charge_id == 1


async def test_polls_without_pods(hass, bypass_get_data, freezer):
    """With no pods there are no entities, but polling continues"""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG)
    entry.add_to_hass(hass)
    with patch(
        "podpointclient.client.PodPointClient.async_get_all_pods", return_value=[]
    ) as pods:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pods.reset_mock()

        freezer.tick(timedelta(seconds=301))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    pods.assert_called()


def test_service_exception_is_shown_to_users():
    assert issubclass(PodPointServiceException, HomeAssistantError)


async def set_up(hass, data=MOCK_CONFIG):
    entry = MockConfigEntry(domain=DOMAIN, data=data, entry_id="test")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_rotated_refresh_token_is_saved(hass, bypass_get_data):
    """A new token is stored, unless reauthentication already replaced it"""
    entry = await set_up(hass, {**MOCK_CONFIG, CONF_REFRESH_TOKEN: "old"})
    save = entry.runtime_data.api.auth._on_refresh_token

    save("new")
    assert entry.data[CONF_REFRESH_TOKEN] == "new"

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_REFRESH_TOKEN: "reauth"}
    )
    save("stale")
    assert entry.data[CONF_REFRESH_TOKEN] == "reauth"


async def test_options_change_reloads(hass, bypass_get_data):
    entry = await set_up(hass)
    old_coordinator = entry.runtime_data

    hass.config_entries.async_update_entry(entry, options={CONF_HTTP_DEBUG: True})
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator is not old_coordinator
    assert coordinator.config_entry.options[CONF_HTTP_DEBUG] is True


async def test_stop_charge_now_service(hass, bypass_get_data):
    await set_up(hass)

    with patch(
        "podpointclient.client.PodPointClient.async_delete_charge_override",
        return_value=True,
    ) as delete:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_STOP_CHARGE_NOW,
            {"config_entry_id": "test"},
            blocking=True,
        )

    delete.assert_called_once()


@pytest.mark.parametrize("latest_ended,expected", [(True, 0), (False, 5.0)])
async def test_current_energy_from_latest_charge(
    hass, bypass_get_data, latest_ended, expected
):
    """A stale open charge does not set the current energy"""
    latest = charge(2, ended=latest_ended)
    latest.kwh_used = 5.0
    stale = charge(1, ended=False)
    stale.kwh_used = 9.0
    coordinator = await refreshed(hass, [latest, stale])

    assert coordinator.data[0].current_kwh == expected


async def test_no_personal_data_in_attributes(hass, bypass_get_data):
    """No entity exposes account details or the home's location"""
    entry = await set_up(hass)

    personal = {
        "uuid",
        "user_id",
        "uid",
        "email",
        "first_name",
        "last_name",
        "billing_address",
        "phone",
        "mobile",
        "vehicle",
        "unit",
        "location",
        "lat",
        "lng",
        "address_id",
        "address1",
        "address2",
        "town",
        "postcode",
        "country",
    }

    def keys(value):
        if isinstance(value, dict):
            for key, item in value.items():
                # Charge schedules have their own uid, which is not the account's
                if key != "charge_schedules":
                    yield key
                    yield from keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from keys(item)

    states = hass.states.async_all()
    assert any("account" in state.attributes for state in states)
    assert any("ppid" in state.attributes for state in states)
    for state in states:
        assert not personal & set(keys(dict(state.attributes))), state.entity_id
        assert "podpoint@example.com" not in str(state.attributes), state.entity_id


async def test_null_charge_values_count_as_zero(hass, bypass_get_data):
    """Pod Point can send null energy and duration for a charge"""
    empty = charge(1, ended=False)
    empty.kwh_used = None
    empty.duration = None

    coordinator = await refreshed(hass, [empty])

    assert coordinator.last_update_success
    assert coordinator.data[0].total_kwh == 0
    assert coordinator.data[0].total_charge_seconds == 0
    assert coordinator.data[0].current_kwh == 0


async def test_schedule_without_end_day(hass, bypass_get_data, freezer):
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-12-23 12:00:00+00:00")
    coordinator = await subject_with_data(hass)
    entity = PodPointEntity(coordinator, Mock(), 0)
    coordinator.data[0].charge_schedules = [
        Schedule(day, "00:00:00", None, "07:00:00", ScheduleStatus(is_active=True))
        for day in range(1, 8)
    ]

    assert entity.charging_allowed is False


async def test_current_energy_without_start_time(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    entity = PodPointCurrentEnergySensor(coordinator, Mock(), 0)
    open_charge = charge(1, ended=False)
    open_charge.starts_at = None
    coordinator.data[0].charges = [open_charge]

    assert entity.last_reset is None


async def test_balance_unavailable_without_account(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    entity = PodPointAccountBalanceEntity(coordinator, Mock())
    assert entity.available

    for user in (Mock(account=None), None):
        coordinator.user = user

        assert not entity.available
        assert entity.native_value is None
        assert entity.native_unit_of_measurement is None
        assert entity.unique_id is None

        add = Mock()
        await sensor_setup(hass, Mock(runtime_data=coordinator), add)
        assert not any(
            isinstance(item, PodPointAccountBalanceEntity)
            for item in add.call_args.args[0]
        )


async def test_missing_firmware_details(hass, bypass_get_data):
    coordinator = await subject_with_data(hass)
    entity = PodUpdateEntity(coordinator, UPDATE_ENTITY_TYPES, Mock(), 0)
    coordinator.data[0].firmware = Firmware({"update_status": {}})
    coordinator.data[0].firmware.update_status = Mock(is_update_available=True)

    assert entity.latest_version is None
    assert entity.serial_number == coordinator.data[0].ppid
    assert PodPointEntity.compare_state(None, None) is None
