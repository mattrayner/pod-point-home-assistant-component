"""Test that failures to reach Pod Point say why, without personal details."""

from unittest.mock import patch

from homeassistant.exceptions import HomeAssistantError
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    ApiTimeoutError,
)
import pytest

from .test_quality import CLIENT, set_up

SECRET = "https://pod.example/?token=SECRET"


@pytest.mark.parametrize(
    "raised,reason",
    [
        (ApiTimeoutError(f"Timeout error fetching {SECRET}"), "timed out"),
        (TimeoutError(SECRET), "timed out"),
        (ApiConnectionError(f"Error connecting {SECRET}"), "connection failed"),
        (ApiServerError(503, SECRET), "server error 503"),
        (ApiServerError(429, SECRET), "server error 429"),
        (APIError(SECRET, status=200), "unexpected reply, status 200"),
    ],
)
async def test_failure_reason(hass, bypass_get_data, caplog, raised, reason):
    """Both a failed update and a failed command give the reason."""
    coordinator = (await set_up(hass)).runtime_data
    message = f"Unable to connect to Pod Point ({reason})"
    caplog.clear()

    with patch(f"{CLIENT}.async_get_all_pods", side_effect=raised):
        await coordinator.async_refresh()
    logged = [r for r in caplog.records if message in r.getMessage()]
    assert len(logged) == 1
    assert "SECRET" not in logged[0].getMessage()

    async def command():
        raise raised

    with pytest.raises(HomeAssistantError) as error:
        await coordinator.async_send_command(command())
    assert message in str(error.value)
    assert "SECRET" not in str(error.value)
