"""Test removal of devices for pods which are missing from the account."""

from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from podpointclient.errors import ApiConnectionError
from podpointclient.factories import FirmwareFactory, PodFactory
import pytest

from custom_components.pod_point import (
    ABSENCES,
    _is_current_device,
    async_remove_config_entry_device,
)
from custom_components.pod_point.const import CONF_EMAIL, DOMAIN
from custom_components.pod_point.migration import async_remove_from_entry

from .const import MOCK_CONFIG
from .fixtures import FIRMWARE_COMPLETE_FIXTURE, POD_COMPLETE_FIXTURE
from .ha import MockConfigEntry
from .test_quality import CLIENT, set_up

FIRST = POD_COMPLETE_FIXTURE
SECOND = {**POD_COMPLETE_FIXTURE, "id": 1, "unit_id": 1, "ppid": "PSL-2"}
STATUS = "sensor.psl_2_status"


class Account:
    """The pods which the API currently returns."""

    def __init__(self):
        self.pods = [FIRST, SECOND]
        self.error = None

    async def get_pods(self, *args, **kwargs):
        if self.error:
            raise self.error
        return PodFactory().build_pods({"pods": self.pods})


async def get_firmware(*args, pod, **kwargs):
    firmware = FirmwareFactory().build_firmwares(FIRMWARE_COMPLETE_FIXTURE)
    firmware[0].serial_number = f"serial-{pod.ppid}"
    return firmware


@pytest.fixture(name="account")
def account_fixture(bypass_get_data):
    account = Account()
    with patch(f"{CLIENT}.async_get_all_pods", new=account.get_pods), patch(
        f"{CLIENT}.async_get_firmware", new=get_firmware
    ):
        yield account


def device(hass, ppid="PSL-2"):
    return next(
        (
            each
            for each in dr.async_entries_for_config_entry(dr.async_get(hass), "test")
            if each.name == ppid
        ),
        None,
    )


async def refresh(hass, entry, times=1):
    for _ in range(times):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


def available(hass, entity_id=STATUS):
    return hass.states.get(entity_id).state != "unavailable"


async def test_pod_missing_once_recovers(hass, account):
    entry = await set_up(hass)
    coordinator = entry.runtime_data
    device_id = device(hass).id
    totals = [(pod.total_kwh, len(pod.charges)) for pod in coordinator.data]

    account.pods = [FIRST]
    await refresh(hass, entry)

    assert coordinator.last_update_success
    assert device(hass).id == device_id
    assert not available(hass)
    assert available(hass, "sensor.psl_123456_status")
    assert [(pod.total_kwh, len(pod.charges)) for pod in coordinator.data] == totals

    account.pods = [SECOND, FIRST]
    await refresh(hass, entry)

    assert entry.runtime_data is coordinator
    assert available(hass)
    assert [pod.ppid for pod in coordinator.data] == ["PSL-123456", "PSL-2"]
    assert coordinator.absences == {}


async def test_pod_missing_three_times_is_removed(hass, account):
    entry = await set_up(hass)
    account.pods = [FIRST]

    await refresh(hass, entry, 2)
    assert device(hass) is not None

    await refresh(hass, entry)

    assert device(hass) is None
    assert hass.states.get(STATUS) is None
    assert [pod.ppid for pod in entry.runtime_data.data] == ["PSL-123456"]
    assert available(hass, "sensor.psl_123456_status")


async def test_reappearing_resets_and_failures_do_not_count(hass, account):
    entry = await set_up(hass)
    account.pods = [FIRST]
    await refresh(hass, entry, 2)

    account.pods = [FIRST, SECOND]
    await refresh(hass, entry)
    account.pods = [FIRST]
    await refresh(hass, entry, 2)
    assert device(hass) is not None

    account.error = ApiConnectionError("boom")
    await refresh(hass, entry, 3)
    account.error = None
    account.pods = []
    await refresh(hass, entry, 3)
    assert device(hass) is not None

    account.pods = [FIRST]
    await refresh(hass, entry)
    assert device(hass) is None


async def test_pod_missing_at_startup_returns(hass, account):
    entry = await set_up(hass)
    registry = dr.async_get(hass)
    registry.async_update_device(device(hass).id, name_by_user="Garage")
    device_id = device(hass).id

    account.pods = [FIRST]
    await hass.config_entries.async_reload("test")
    await hass.async_block_till_done()
    await refresh(hass, entry)

    assert device(hass).id == device_id
    assert not available(hass)

    account.pods = [FIRST, SECOND]
    await refresh(hass, entry)

    assert device(hass).id == device_id
    assert device(hass).name_by_user == "Garage"
    assert available(hass)
    assert entry.runtime_data.absences == {}


async def test_pod_missing_at_startup_is_removed(hass, account):
    entry = await set_up(hass)
    account.pods = [FIRST]
    await hass.config_entries.async_reload("test")
    await hass.async_block_till_done()
    coordinator = entry.runtime_data

    await refresh(hass, entry, 2)

    assert device(hass) is None
    assert entry.runtime_data is coordinator


async def test_pod_without_a_device_is_dropped(hass, account):
    entry = await set_up(hass)
    dr.async_get(hass).async_remove_device(device(hass).id)
    account.pods = [FIRST]

    await refresh(hass, entry, 3)

    assert len(entry.runtime_data.data) == 1


async def test_device_is_kept_while_nothing_is_known(hass, account):
    entry = await set_up(hass)
    account.error = ApiConnectionError("offline")
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY

    assert not await async_remove_config_entry_device(hass, entry, device(hass))


async def test_manually_deleted_pod_is_recreated_on_return(hass, account):
    entry = await set_up(hass)
    assert not await async_remove_config_entry_device(hass, entry, device(hass))
    account.pods = [FIRST]
    await refresh(hass, entry)

    assert await async_remove_config_entry_device(hass, entry, device(hass))
    dr.async_get(hass).async_remove_device(device(hass).id)
    await hass.async_block_till_done()
    await refresh(hass, entry)

    account.pods = [FIRST, SECOND]
    await refresh(hass, entry)

    assert device(hass) is not None
    assert er.async_get(hass).async_get(STATUS) is not None
    assert available(hass)


def firmware_issue(hass, ppid="PSL-2"):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"firmware_update_{ppid}")


async def get_outdated_firmware(*args, pod, **kwargs):
    firmware = await get_firmware(pod=pod)
    firmware[0].update_status.is_update_available = True
    return firmware


async def second_account(hass):
    other = MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_CONFIG, CONF_EMAIL: "other@example.com"},
        entry_id="other",
        unique_id="other@example.com",
    )
    other.add_to_hass(hass)
    await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    return other


async def test_firmware_notice_goes_with_the_pod(hass, account):
    with patch(f"{CLIENT}.async_get_firmware", new=get_outdated_firmware):
        entry = await set_up(hass)
        assert firmware_issue(hass)
        account.pods = [FIRST]
        await refresh(hass, entry, 3)

        assert not firmware_issue(hass)
        assert firmware_issue(hass, FIRST["ppid"])

        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        assert not firmware_issue(hass, FIRST["ppid"])


async def test_other_account_takes_over_when_one_is_removed(hass, account):
    with patch(f"{CLIENT}.async_get_firmware", new=get_outdated_firmware):
        entry = await set_up(hass)
        await second_account(hass)

        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

        for entity_id in (STATUS, "sensor.pod_point_balance"):
            assert available(hass, entity_id)
            assert er.async_get(hass).async_get(entity_id).config_entry_id == "other"
        assert firmware_issue(hass)


async def test_other_account_takes_over_a_pod_which_one_has_lost(hass, account):
    entry = await set_up(hass)
    await second_account(hass)

    async def get_pods(client, *args, **kwargs):
        other = client.email == "other@example.com"
        return PodFactory().build_pods({"pods": [FIRST, SECOND] if other else [FIRST]})

    with patch(f"{CLIENT}.async_get_all_pods", new=get_pods):
        await refresh(hass, entry, 3)

    assert available(hass)
    assert er.async_get(hass).async_get(STATUS).config_entry_id == "other"


async def test_tidies_up_when_the_device_was_deleted_by_hand(hass, account):
    with patch(f"{CLIENT}.async_get_firmware", new=get_outdated_firmware):
        entry = await set_up(hass)
        account.pods = [FIRST]
        await refresh(hass, entry)
        dr.async_get(hass).async_remove_device(device(hass).id)
        await refresh(hass, entry, 2)

    assert not firmware_issue(hass)
    assert firmware_issue(hass, FIRST["ppid"])


def test_is_current_device_ignores_none_ppid():
    """A pod with ppid=None must not match a device with name=None or (DOMAIN, None)."""
    pod = PodFactory().build_pods({"pods": [FIRST]})[0]
    pod.ppid = None
    pod.firmware = None
    device_with_none = SimpleNamespace(name=None, identifiers={(DOMAIN, None)})

    assert _is_current_device(device_with_none, [pod]) is False


async def test_remove_entry_clears_absences(hass, account):
    """Removing a config entry drops its stored absence counts."""
    entry = await set_up(hass)
    account.pods = [FIRST]
    await refresh(hass, entry)
    assert entry.entry_id in hass.data.get(ABSENCES, {})

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.entry_id not in hass.data.get(ABSENCES, {})


async def test_manual_device_deletion_cleans_up_firmware_issue(hass, account):
    """Removing a device manually deletes its firmware repair issue unless shared."""
    with patch(f"{CLIENT}.async_get_firmware", new=get_outdated_firmware):
        entry = await set_up(hass)
        assert firmware_issue(hass)

        account.pods = [FIRST]
        await refresh(hass, entry)

        assert await async_remove_config_entry_device(hass, entry, device(hass))
        await hass.async_block_till_done()
        assert not firmware_issue(hass)
        assert firmware_issue(hass, FIRST["ppid"])


async def test_other_account_takes_over_as_soon_as_a_device_is_deleted(hass, account):
    entry = await set_up(hass)
    other = await second_account(hass)

    async def get_pods(client, *args, **kwargs):
        lost = client.email != "other@example.com"
        return PodFactory().build_pods({"pods": [FIRST] if lost else [FIRST, SECOND]})

    with patch(f"{CLIENT}.async_get_all_pods", new=get_pods):
        await refresh(hass, entry)
        # As Home Assistant does it, with nothing in between
        deleted = device(hass)
        assert await async_remove_config_entry_device(hass, entry, deleted)
        async_remove_from_entry(dr.async_get(hass), deleted, entry.entry_id)
        await hass.async_block_till_done()

        assert er.async_get(hass).async_get(STATUS).config_entry_id == "other"
        assert available(hass)

        # Nor is it reloaded again once the pod has been missing for long enough
        coordinator = other.runtime_data
        await refresh(hass, entry, 3)
        assert other.runtime_data is coordinator
