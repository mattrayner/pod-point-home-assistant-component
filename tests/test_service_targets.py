"""Test choosing which pod the actions command."""

from unittest.mock import patch

from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pod_point.const import (
    DOMAIN,
    SERVICE_CHARGE_NOW,
    SERVICE_STOP_CHARGE_NOW,
)
from custom_components.pod_point.services import PodPointServiceValidationError

from .test_quality import CLIENT, set_up
from .test_stale_devices import FIRST, SECOND, account_fixture, device, refresh

SERVICES = [
    (SERVICE_CHARGE_NOW, "async_set_charge_override", {"hours": 1}),
    (SERVICE_STOP_CHARGE_NOW, "async_delete_charge_override", {}),
]


async def call(hass, service, method, data):
    """Call an action, returning the PPID of the pod which was commanded."""
    with patch(f"{CLIENT}.{method}", return_value=True) as command:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
    command.assert_called_once()
    return command.call_args.kwargs["pod"].ppid


async def rejected(hass, service, method, data):
    """Call an action which must not send anything, returning why."""
    with patch(f"{CLIENT}.{method}") as command, pytest.raises(
        PodPointServiceValidationError
    ) as error:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
    command.assert_not_called()
    return error.value.translation_key


@pytest.mark.parametrize("service,method,data", SERVICES)
async def test_choose_a_pod(hass, account, service, method, data):
    await set_up(hass)

    for ppid in ("PSL-123456", "PSL-2"):
        target = {**data, "device_id": device(hass, ppid).id}
        assert await call(hass, service, method, target) == ppid
        target["config_entry_id"] = "test"
        assert await call(hass, service, method, target) == ppid

    only_entry = {**data, "config_entry_id": "test"}
    assert await rejected(hass, service, method, only_entry) == "choose_pod"
    assert await rejected(hass, service, method, data) == "no_target"


@pytest.mark.parametrize("service,method,data", SERVICES)
async def test_bad_targets(hass, account, service, method, data):
    entry = await set_up(hass)
    registry = dr.async_get(hass)
    pod_device = device(hass).id

    other = MockConfigEntry(domain="other", entry_id="other")
    other.add_to_hass(hass)
    foreign = registry.async_get_or_create(
        config_entry_id="other", identifiers={("other", "1")}
    )
    # A second account which does not have the pod
    MockConfigEntry(domain=DOMAIN, entry_id="second").add_to_hass(hass)

    for target, key in (
        ({"device_id": "nope"}, "device_not_found"),
        ({"device_id": ""}, "device_not_found"),
        ({"device_id": foreign.id}, "device_not_pod_point"),
        ({"device_id": foreign.id, "config_entry_id": "test"}, "device_not_pod_point"),
        ({"device_id": pod_device, "config_entry_id": "nope"}, "entry_not_found"),
        ({"device_id": pod_device, "config_entry_id": "second"}, "entry_not_loaded"),
    ):
        assert await rejected(hass, service, method, {**data, **target}) == key

    assert await hass.config_entries.async_unload(entry.entry_id)
    target = {**data, "device_id": pod_device}
    assert await rejected(hass, service, method, target) == "entry_not_loaded"


async def test_pod_on_another_account(hass, account):
    await set_up(hass)
    second = MockConfigEntry(domain=DOMAIN, entry_id="second")
    second.add_to_hass(hass)
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id="second", identifiers={(DOMAIN, "elsewhere")}
    )

    target = {"config_entry_id": "test", "device_id": other.id}
    assert (
        await rejected(hass, SERVICE_STOP_CHARGE_NOW, SERVICES[1][1], target)
        == "device_wrong_entry"
    )


@pytest.mark.parametrize("service,method,data", SERVICES)
async def test_missing_pod_is_never_commanded(hass, account, service, method, data):
    entry = await set_up(hass)
    missing = {**data, "device_id": device(hass).id}
    only_entry = {**data, "config_entry_id": "test"}
    account.pods = [FIRST]
    await refresh(hass, entry)

    assert await rejected(hass, service, method, missing) == "pod_missing"
    # The other pod is not assumed while the missing one may return
    assert await rejected(hass, service, method, only_entry) == "choose_pod"

    # Once it has been dropped, the account has a single pod
    await refresh(hass, entry, 2)
    assert await call(hass, service, method, only_entry) == "PSL-123456"


@pytest.mark.parametrize("service,method,data", SERVICES)
@pytest.mark.parametrize("replacement", [False, True])
async def test_changed_pod_list_is_never_commanded(
    hass, account, service, method, data, replacement
):
    """The refresh fails before the old pods can be marked as missing."""
    account.pods = [FIRST]
    entry = await set_up(hass)
    targets = [
        {**data, "device_id": device(hass, FIRST["ppid"]).id},
        {**data, "config_entry_id": "test"},
    ]

    # Either the account has no pods, or a different one, before any reload
    account.pods = [SECOND] if replacement else []
    with patch.object(hass.config_entries, "async_schedule_reload"):
        await refresh(hass, entry)

    for target in targets:
        assert await rejected(hass, service, method, target) == "pod_missing"

    # The same pod coming back confirms it again
    account.pods = [FIRST]
    await refresh(hass, entry)
    for target in targets:
        assert await call(hass, service, method, target) == "PSL-123456"
