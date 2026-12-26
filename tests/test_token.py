"""Test that the refresh token is kept, so restarts do not use the password."""

from custom_components.pod_point.const import CONF_REFRESH_TOKEN

from .test_quality import set_up


async def test_first_refresh_token_is_saved(hass, bypass_get_data):
    entry = await set_up(hass)
    coordinator = entry.runtime_data

    coordinator.api.auth._on_refresh_token("first")
    await hass.async_block_till_done()

    assert entry.data[CONF_REFRESH_TOKEN] == "first"
    # Saving it must not reload
    assert entry.runtime_data is coordinator


async def test_old_client_cannot_restore_a_token(hass, bypass_get_data):
    """A new password drops the token, and the old client must not put one back"""
    entry = await set_up(hass)
    save = entry.runtime_data.api.auth._on_refresh_token
    data = {**entry.data, "password": "changed"}
    hass.config_entries.async_update_entry(entry, data=data)

    save("stale")

    assert CONF_REFRESH_TOKEN not in entry.data


async def test_save_refresh_token_after_entry_removal_is_safe(hass, bypass_get_data):
    """A post-removal token callback does not raise UnknownEntry."""
    entry = await set_up(hass)
    save = entry.runtime_data.api.auth._on_refresh_token

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    save("late-token")
