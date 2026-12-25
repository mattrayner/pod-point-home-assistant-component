"""Devices which older releases left shared between two accounts."""

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from podpointclient.factories import PodFactory
import pytest
from .ha import MockConfigEntry

from custom_components.pod_point.const import CONF_EMAIL, DOMAIN

from .const import MOCK_CONFIG
from .fixtures import POD_COMPLETE_FIXTURE
from .test_quality import CLIENT
from .test_stale_devices import get_firmware

# From later releases a device only ever belongs to one config entry
pytestmark = pytest.mark.skipif(
    hasattr(dr.DeviceEntry, "config_entry_id"),
    reason="Devices cannot be shared on this version of Home Assistant",
)

PODS = {
    "first": {**POD_COMPLETE_FIXTURE},
    "second": {**POD_COMPLETE_FIXTURE, "id": 2, "unit_id": 2, "ppid": "PSL-2"},
}
UNIQUE_IDS = {
    "first": "pod_point_12234_PSL-123456_status",
    "second": "pod_point_2_PSL-2_status",
}


async def get_pods(client, *args, **kwargs):
    return PodFactory().build_pods({"pods": [PODS[client.email.split("@")[0]]]})


@pytest.fixture(name="accounts")
def accounts_fixture(bypass_get_data):
    with patch(f"{CLIENT}.async_get_all_pods", new=get_pods), patch(
        f"{CLIENT}.async_get_firmware", new=get_firmware
    ):
        yield


def add_shared_device(hass, name):
    """Two entries, and one device with no identifier which both are linked to"""
    registry = dr.async_get(hass)
    # Home Assistant only allows areas which exist
    ar.async_get(hass).async_create("garage")
    for key in PODS:
        MockConfigEntry(
            domain=DOMAIN,
            data={**MOCK_CONFIG, CONF_EMAIL: f"{key}@example.com"},
            entry_id=key,
        ).add_to_hass(hass)
        device = registry.async_get_or_create(
            config_entry_id=key, identifiers={(DOMAIN, "new")}, name=name
        )
    return registry.async_update_device(
        device.id, new_identifiers={(DOMAIN, None)}, area_id="garage"
    )


def add_entity(hass, key, device, unique_id):
    return er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        unique_id,
        config_entry=hass.config_entries.async_get_entry(key),
        device_id=device.id,
    )


def devices(hass, key):
    return dr.async_entries_for_config_entry(dr.async_get(hass), key)


@pytest.mark.parametrize("name", ["PSL-123456", "PSL-2"])
async def test_shared_device_is_split_between_accounts(hass, accounts, name):
    shared = add_shared_device(hass, name)
    entities = {
        key: add_entity(hass, key, shared, unique_id)
        for key, unique_id in UNIQUE_IDS.items()
    }

    await hass.config_entries.async_setup("first")
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    for key, ppid in (("first", "PSL-123456"), ("second", "PSL-2")):
        [device] = devices(hass, key)
        assert device.config_entries == {key}
        assert device.name == ppid
        assert device.identifiers == {(DOMAIN, f"serial-{ppid}")}
        assert device.area_id == "garage"
        entity = registry.async_get(entities[key].entity_id)
        assert entity.id == entities[key].id
        assert entity.device_id == device.id


async def test_other_account_keeps_a_stale_shared_device(hass, accounts):
    shared = add_shared_device(hass, "PSL-GONE")
    # Not a pod of either account, so only the cleanup of stale devices applies
    other = add_entity(hass, "second", shared, "pod_point_old_sensor")
    # An entity of its own, so migration leaves the device to the stale cleanup
    mine = add_entity(hass, "first", shared, "pod_point_gone_sensor")
    await hass.config_entries.async_set_disabled_by(
        "second", config_entries.ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()

    for _ in range(3):
        await hass.config_entries.async_get_entry("first").runtime_data.async_refresh()
        await hass.async_block_till_done()

    device = dr.async_get(hass).async_get(shared.id)
    assert device.config_entries == {"second"}
    assert er.async_get(hass).async_get(other.entity_id).device_id == device.id
    assert er.async_get(hass).async_get(mine.entity_id) is None
