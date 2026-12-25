"""Device registry migration from the identifiers older releases registered."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    label_registry as lr,
)
from podpointclient.factories import FirmwareFactory, PodFactory
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point import async_remove_config_entry_device
from custom_components.pod_point.const import DOMAIN
from custom_components.pod_point.migration import async_migrate_devices

from .const import MOCK_CONFIG
from .fixtures import FIRMWARE_COMPLETE_FIXTURE, POD_COMPLETE_FIXTURE

CLIENT = "podpointclient.client.PodPointClient"
PPID = "PSL-123456"
SERIAL = "123456789"
PREFIX = f"{DOMAIN}_12234_{PPID}"


def add_entry(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)
    return entry


def add_device(hass, identifier, name=PPID, **changes):
    registry = dr.async_get(hass)
    # Home Assistant only allows areas which exist
    if area := changes.get("area_id"):
        ar.async_get(hass).async_get_or_create(area)
    # Created under a placeholder, so registering does not merge or strip devices
    device = registry.async_get_or_create(
        config_entry_id="test", identifiers={(DOMAIN, "new")}, name=name
    )
    return registry.async_update_device(
        device.id, new_identifiers={(DOMAIN, identifier)}, **changes
    )


def add_entity(hass, device, unique_id, platform="sensor", **changes):
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        platform,
        DOMAIN,
        unique_id,
        config_entry=hass.config_entries.async_get_entry("test"),
        device_id=device.id,
    )
    if changes:
        entity = registry.async_update_entity(entity.entity_id, **changes)
    return entity


def devices(hass):
    return dr.async_entries_for_config_entry(dr.async_get(hass), "test")


def build_pod(number=1, serial=None):
    """A pod, with firmware if a serial number is given"""
    data = {**POD_COMPLETE_FIXTURE}
    if number > 1:
        data.update(id=number, unit_id=number, ppid=f"PSL-{number}")
    pod = PodFactory().build_pods({"pods": [data]})[0]
    if serial:
        firmware = FirmwareFactory().build_firmwares(FIRMWARE_COMPLETE_FIXTURE)[0]
        firmware.serial_number = serial
        pod.firmware = firmware
    return pod


async def set_up(hass, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def leave_dangling(hass, device, **changes):
    """Refer to things which do not exist, as older releases allowed"""
    check = "homeassistant.helpers.device_registry._validate_area_and_labels"
    # Not every supported release has the check
    with patch(check, create=True):
        dr.async_get(hass).async_update_device(device.id, **changes)


@pytest.mark.parametrize("other_area", [None, "garage"])
async def test_deleted_areas_and_labels_are_not_copied(
    hass, bypass_get_data, other_area
):
    entry = add_entry(hass)
    add_device(hass, SERIAL)
    stale = add_device(hass, None)
    add_entity(hass, stale, f"{PREFIX}_status")
    leave_dangling(hass, stale, area_id="deleted", labels={"deleted"})
    label = lr.async_get(hass).async_create("Charger").label_id
    other = add_device(hass, PPID, area_id=other_area)
    leave_dangling(hass, other, labels={"deleted", label})

    await set_up(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.LOADED
    [device] = devices(hass)
    assert device.area_id == other_area
    assert device.labels == {label}


@pytest.mark.parametrize("old", [None, PPID, SERIAL])
async def test_device_is_reidentified_in_place(hass, bypass_get_data, old):
    entry = add_entry(hass)
    device = add_device(
        hass,
        old,
        area_id="garage",
        name_by_user="My charger",
        disabled_by=dr.DeviceEntryDisabler.USER,
    )

    await set_up(hass, entry)

    [migrated] = devices(hass)
    assert migrated.id == device.id
    assert migrated.identifiers == {(DOMAIN, SERIAL)}
    assert migrated.name == PPID
    assert migrated.area_id == "garage"
    assert migrated.name_by_user == "My charger"
    assert migrated.disabled_by is dr.DeviceEntryDisabler.USER


async def test_duplicates_are_merged(hass, bypass_get_data):
    """An install which has used every identifier an older release could register"""
    entry = add_entry(hass)
    serial = add_device(hass, SERIAL)
    null = add_device(hass, None, area_id="garage", name_by_user="My charger")
    ppid = add_device(hass, PPID)
    status = add_entity(
        hass,
        null,
        f"{PREFIX}_status",
        new_entity_id="sensor.my_status",
        name="Mine",
    )
    hidden = add_entity(
        hass,
        ppid,
        f"{PREFIX}_charge_mode",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    # Left behind by something this release does not create
    orphan = add_entity(hass, null, "pod_point_old_sensor")

    await set_up(hass, entry)

    [device] = devices(hass)
    assert device.id == serial.id
    assert device.identifiers == {(DOMAIN, SERIAL)}
    assert device.area_id == "garage"
    assert device.name_by_user == "My charger"
    registry = er.async_get(hass)
    for entity in (status, hidden, orphan):
        migrated = registry.async_get(entity.entity_id)
        assert migrated.id == entity.id
        assert migrated.unique_id == entity.unique_id
        assert migrated.device_id == device.id
    assert registry.async_get("sensor.my_status").name == "Mine"
    assert hass.states.get("sensor.my_status") is not None
    assert registry.async_get(hidden.entity_id).disabled_by == "user"
    assert not await async_remove_config_entry_device(hass, entry, device)

    # Running it again changes nothing
    before = devices(hass)
    async_migrate_devices(hass, entry, entry.runtime_data.data)
    assert devices(hass) == before


async def test_customised_device_is_kept_without_a_serial_device(hass):
    add_entry(hass)
    add_device(hass, PPID)
    used = add_device(hass, None, area_id="garage")
    add_entity(hass, used, f"{PREFIX}_status")

    async_migrate_devices(
        hass, hass.config_entries.async_get_entry("test"), [build_pod(serial=SERIAL)]
    )

    [device] = devices(hass)
    assert device.id == used.id
    assert device.identifiers == {(DOMAIN, SERIAL)}


async def test_unused_keeper_takes_on_disabled_state(hass):
    entry = add_entry(hass)
    keeper = add_device(hass, SERIAL)
    disabled = add_device(hass, None, disabled_by=dr.DeviceEntryDisabler.USER)
    entity = add_entity(
        hass,
        disabled,
        f"{PREFIX}_status",
        disabled_by=er.RegistryEntryDisabler.DEVICE,
    )

    async_migrate_devices(hass, entry, [build_pod(serial=SERIAL)])

    [device] = devices(hass)
    assert device.id == keeper.id
    assert device.disabled_by is dr.DeviceEntryDisabler.USER
    assert er.async_get(hass).async_get(entity.entity_id).disabled_by == "device"


async def test_entity_leaving_a_disabled_device_is_enabled(hass):
    entry = add_entry(hass)
    keeper = add_device(hass, SERIAL)
    add_entity(hass, keeper, f"{PREFIX}_charge_mode")
    disabled = add_device(hass, None, disabled_by=dr.DeviceEntryDisabler.USER)
    entity = add_entity(
        hass,
        disabled,
        f"{PREFIX}_status",
        disabled_by=er.RegistryEntryDisabler.DEVICE,
    )

    async_migrate_devices(hass, entry, [build_pod(serial=SERIAL)])

    assert er.async_get(hass).async_get(entity.entity_id).disabled_by is None


@pytest.mark.parametrize("name", [PPID, "PSL-2", "PSL-GONE"])
async def test_shared_null_device_is_split(hass, name):
    entry = add_entry(hass)
    shared = add_device(hass, None, name=name, area_id="garage")
    first = add_entity(hass, shared, f"{PREFIX}_status")
    second = add_entity(hass, shared, f"{DOMAIN}_2_PSL-2_status")
    pods = [build_pod(serial=SERIAL), build_pod(2, serial="222")]

    result = async_migrate_devices(hass, entry, pods)

    assert result == {PPID: SERIAL, "PSL-2": "222"}
    found = {device.name: device for device in devices(hass)}
    assert set(found) == {PPID, "PSL-2"}
    assert found[PPID].identifiers == {(DOMAIN, SERIAL)}
    assert found["PSL-2"].identifiers == {(DOMAIN, "222")}
    assert {device.area_id for device in found.values()} == {"garage"}
    assert shared.id in {device.id for device in found.values()}
    registry = er.async_get(hass)
    assert registry.async_get(first.entity_id).device_id == found[PPID].id
    assert registry.async_get(second.entity_id).device_id == found["PSL-2"].id

    before = devices(hass)
    assert async_migrate_devices(hass, entry, pods) == result
    assert devices(hass) == before


@pytest.mark.parametrize(
    "registered,expected",
    [
        ([SERIAL], SERIAL),
        ([PPID], PPID),
        ([PPID, SERIAL], SERIAL),
        ([None, PPID], PPID),
        # None is not an identifier which can be registered again
        ([None], PPID),
        ([], PPID),
    ],
)
async def test_identity_does_not_flap_without_firmware(
    hass, bypass_get_data, registered, expected
):
    entry = add_entry(hass)
    existing = {identifier: add_device(hass, identifier) for identifier in registered}

    with patch(f"{CLIENT}.async_get_firmware", return_value=[]):
        await set_up(hass, entry)

    [device] = devices(hass)
    assert device.identifiers == {(DOMAIN, expected)}
    if expected in existing:
        assert device.id == existing[expected].id
    entities = er.async_entries_for_config_entry(er.async_get(hass), "test")
    assert {e.device_id for e in entities if e.unique_id.startswith(PREFIX)} == {
        device.id
    }
    assert not await async_remove_config_entry_device(hass, entry, device)


async def test_other_devices_are_left_for_stale_removal(hass, bypass_get_data):
    entry = add_entry(hass)
    gone = add_device(hass, None, name="PSL-GONE")

    await set_up(hass, entry)
    assert dr.async_get(hass).async_get(gone.id) is not None
    await entry.runtime_data.async_refresh()
    await entry.runtime_data.async_refresh()

    assert dr.async_get(hass).async_get(gone.id) is None
    [device] = devices(hass)
    assert device.identifiers == {(DOMAIN, SERIAL)}


async def test_null_serial_does_not_protect_null_devices(hass, bypass_get_data):
    entry = add_entry(hass)
    await set_up(hass, entry)
    gone = add_device(hass, None, name="PSL-GONE")
    entry.runtime_data.data[0].firmware.serial_number = None

    assert await async_remove_config_entry_device(hass, entry, gone)


async def test_stored_null_identifier_loads(hass, hass_storage):
    add_entry(hass)
    device = add_device(hass, None)
    registry = dr.async_get(hass)
    loaded = dr.DeviceRegistry(hass)
    # The test registry's own store does not write in older releases
    await loaded._store.async_save(registry._data_to_save())
    await loaded.async_load()

    assert loaded.async_get(device.id).identifiers == {(DOMAIN, None)}
