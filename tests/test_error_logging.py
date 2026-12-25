"""Test that failures to reach Pod Point say why, without personal details."""

import logging
from unittest.mock import patch

from homeassistant.exceptions import HomeAssistantError
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    ApiTimeoutError,
    SignInError,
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
        (SignInError(404), "unexpected reply when signing in, status 404"),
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


async def test_command_rejection_and_optional_logs_redact_details(
    hass, bypass_get_data, caplog
):
    """Command rejections, optional failures, and unexpected errors omit raw details and ppid."""
    coordinator = (await set_up(hass)).runtime_data
    caplog.set_level(logging.DEBUG)
    caplog.clear()

    async def rejected():
        raise APIError(f"Rejected {SECRET}", status=400)

    with pytest.raises(HomeAssistantError):
        await coordinator.async_send_command(rejected())

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("unexpected reply, status 400" in m for m in warnings)
    assert "SECRET" not in caplog.text

    caplog.clear()
    with patch(
        f"{CLIENT}.async_get_firmware", side_effect=APIError(SECRET, status=404)
    ):
        coordinator.firmware_refresh = 1
        await coordinator.async_refresh()
    assert "PSL-123456" not in "".join(
        r.getMessage()
        for r in caplog.records
        if r.levelno in (logging.WARNING, logging.INFO)
    )
    assert "SECRET" not in caplog.text

    caplog.clear()
    with patch(f"{CLIENT}.async_get_all_pods", side_effect=RuntimeError("SECRET_BOOM")):
        await coordinator.async_refresh()
    debug_records = [
        r
        for r in caplog.records
        if r.getMessage().startswith("Unexpected error from Pod Point (RuntimeError)")
    ]
    assert len(debug_records) == 1
    assert debug_records[0].exc_info is None
    # Where it happened, but not the message
    assert "SECRET_BOOM" not in caplog.text
    assert "coordinator.py" in debug_records[0].getMessage()
