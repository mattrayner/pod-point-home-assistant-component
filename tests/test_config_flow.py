"""Test pod_point config flow."""

from types import MappingProxyType
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info import dhcp
from homeassistant.core import HomeAssistant
import pytest
from podpointclient.errors import (
    APIError,
    ApiConnectionError,
    ApiServerError,
    AuthError,
    MfaError,
    MfaRequired,
    SessionError,
)
from .ha import MockConfigEntry

from custom_components.pod_point.const import (
    BINARY_SENSOR,
    CONF_EMAIL,
    CONF_HTTP_DEBUG,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    PLATFORMS,
    SELECT,
    SENSOR,
    SWITCH,
    UPDATE,
)

from .const import MOCK_CONFIG

DHCP_SERVICE_INFO = dhcp.DhcpServiceInfo(
    hostname="podpoint-245EBE000000",
    ip="192.168.1.200",
    # Home Assistant requires this unformatted and lowercase. An uppercase value now
    # raises "ValueError: macaddress is not correctly formatted" at import time,
    # which fails collection of this entire module - and with it the whole suite.
    macaddress="245ebe000000",
)


# This fixture bypasses the actual setup of the integration
# since we only want to test the config flow. We test the
# actual functionality of the integration in other test modules.
@pytest.fixture(autouse=True)
def bypass_setup_fixture():
    """Prevent setup."""
    with patch(
        "custom_components.pod_point.async_setup",
        return_value=True,
    ), patch(
        "custom_components.pod_point.async_setup_entry",
        return_value=True,
    ):
        yield


# Here we simiulate a successful config flow from the backend.
# Note that we use the `bypass_get_data` fixture here because
# we want the config flow validation to succeed during the test.
@pytest.mark.asyncio
async def test_successful_config_flow(hass, bypass_get_data):
    """Test a successful config flow."""
    # Initialize a config flow
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    # Check that the config flow shows the user form as the first step
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    # If a user were to enter `test_username` for username and `test_password`
    # for password, it would result in this function call
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    # Check that the config flow is complete and a new entry is created with
    # the input data
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "test@example.com"
    assert result["data"] == MOCK_CONFIG
    assert result["result"]


# Here we simiulate a successful reauth config flow from the backend.
# Note that we use the `bypass_get_data` fixture here because
# we want the config flow validation to succeed during the test.
@pytest.mark.asyncio
async def test_reauth_config_flow(hass, bypass_get_data):
    """Test a successful config flow."""
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)

    # Initialize a config flow
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    result = flows[0]

    # Check that the config flow shows the reauth form as the first step
    # assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    # If a user were to confirm the re-auth start, this function call
    result_2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={}
    )

    # It should load the user form
    assert result_2["type"] == FlowResultType.FORM
    assert result_2["step_id"] == "user"

    updated_config = {**MOCK_CONFIG, CONF_PASSWORD: "NewH8x0rP455!"}

    # If a user entered a new password, this would happen
    result_3 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=updated_config
    )

    # Reauthentication updates the existing entry.
    assert result_3["type"] == FlowResultType.ABORT
    assert result_3["reason"] == "reauth_successful"
    assert entry.data == updated_config


# In this case, we want to simulate a failure during the config flow.
# We use the `error_on_get_data` mock instead of `bypass_get_data`
# (note the function parameters) to raise an Exception during
# validation of the input config.
@pytest.mark.asyncio
async def test_failed_config_flow(hass):
    """Test a failed config flow due to credential validation failure."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch(
        "podpointclient.client.PodPointClient.async_credentials_verified",
        side_effect=AuthError(401, "AUTH_ERROR_MESSAGE"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=MOCK_CONFIG
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "auth"}


# Our config flow also has an options flow, so we must test it as well.
@pytest.mark.asyncio
async def test_options_flow(hass, bypass_get_data):
    """Test an options flow."""
    # Create a new MockConfigEntry and add to HASS (we're bypassing config
    # flow entirely)
    entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    entry.add_to_hass(hass)

    # Initialize an options flow
    result = await hass.config_entries.options.async_init(entry.entry_id)

    # Verify that the first options step is a user form
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    # Enter some fake data into the form
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={platform: platform != SENSOR for platform in PLATFORMS},
    )

    # Verify that the flow finishes
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "test@example.com"

    # Verify that the options were updated
    assert entry.options == MappingProxyType(
        {
            BINARY_SENSOR: True,
            SELECT: True,
            SENSOR: False,
            SWITCH: True,
            UPDATE: True,
            CONF_HTTP_DEBUG: False,
        }
    )


# Our config flow also has an DHCP flow, so we must test it as well.
@pytest.mark.asyncio
async def test_dhcp_flow(hass: HomeAssistant, bypass_get_data) -> None:
    """Test that DHCP discovery works."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        data=DHCP_SERVICE_INFO,
        context={"source": config_entries.SOURCE_DHCP},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input=MOCK_CONFIG
    )

    assert result2["type"] == "create_entry"
    assert result2["data"] == MOCK_CONFIG


@pytest.mark.asyncio
async def test_dhcp_login_error(hass: HomeAssistant, bypass_get_data) -> None:
    """Test DHCP login error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        data=DHCP_SERVICE_INFO,
        context={"source": config_entries.SOURCE_DHCP},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    with patch(
        "podpointclient.client.PodPointClient.async_credentials_verified",
        return_value=False,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            MOCK_CONFIG,
        )
        assert result["errors"] == {"base": "no_pods"}


@pytest.mark.parametrize("reauth", [False, True])
async def test_mfa_account_is_rejected(hass, reauth):
    """No SMS is requested and the user is told 2FA cannot be used."""
    if reauth:
        data = {**MOCK_CONFIG, CONF_REFRESH_TOKEN: "old-token"}
        entry = MockConfigEntry(domain=DOMAIN, data=data)
        entry.add_to_hass(hass)
        entry.async_start_reauth(hass)
        await hass.async_block_till_done()
        flow = hass.config_entries.flow.async_progress()[0]
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    else:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )

    client = MagicMock()
    client.async_credentials_verified = AsyncMock(side_effect=MfaRequired())
    client.auth.async_start_mfa = AsyncMock()

    with patch(
        "custom_components.pod_point.config_flow.PodPointClient", return_value=client
    ):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], MOCK_CONFIG
        )

    client.auth.async_start_mfa.assert_not_awaited()
    assert flow["step_id"] == "user"
    assert flow["errors"] == {"base": "mfa_unsupported"}
    if reauth:
        assert entry.data == data


@pytest.mark.parametrize(
    "exception,error",
    [
        (MfaError(200, "Expected exactly one enrolled SMS factor"), "mfa_unsupported"),
        (ApiConnectionError("offline"), "cannot_connect"),
        (ApiServerError(503, "BODY"), "cannot_connect"),
        (SessionError(401, "BODY"), "session"),
    ],
)
async def test_password_sign_in_errors(hass, exception, error):
    """Errors during password sign-in are reported on the login form."""
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "podpointclient.client.PodPointClient.async_credentials_verified",
        side_effect=exception,
    ):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], MOCK_CONFIG
        )

    assert flow["step_id"] == "user"
    assert flow["errors"] == {"base": error}


async def test_cannot_connect_is_logged_without_details(hass, caplog):
    """Only the exception type and status are logged."""
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "podpointclient.client.PodPointClient.async_credentials_verified",
        side_effect=ApiServerError(503, "SECRET_BODY"),
    ):
        await hass.config_entries.flow.async_configure(flow["flow_id"], MOCK_CONFIG)

    assert "Could not connect to Pod Point: ApiServerError (HTTP status 503)" in (
        caplog.text
    )
    assert "SECRET_BODY" not in caplog.text
    assert MOCK_CONFIG[CONF_PASSWORD] not in caplog.text


async def test_reauth_with_whitespace_in_stored_email(hass, bypass_get_data):
    """Entries saved with whitespace around the email can re-authenticate."""
    data = {**MOCK_CONFIG, CONF_EMAIL: " Test@Example.com "}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow.async_progress()[0]
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], MOCK_CONFIG
    )

    assert result["reason"] == "reauth_successful"
    assert entry.data == MOCK_CONFIG


@pytest.mark.asyncio
async def test_dhcp_ignored_entry_does_not_abort_discovery(hass: HomeAssistant):
    """An ignored config entry must not abort DHCP discovery for a new pod."""
    ignored = MockConfigEntry(
        domain=DOMAIN,
        source=config_entries.SOURCE_IGNORE,
        unique_id="00:11:22:33:44:55",
        data={},
    )
    ignored.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        data=DHCP_SERVICE_INFO,
        context={"source": config_entries.SOURCE_DHCP},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    existing = MockConfigEntry(
        domain=DOMAIN,
        unique_id="other@example.com",
        data=MOCK_CONFIG,
    )
    existing.add_to_hass(hass)
    aborted = await hass.config_entries.flow.async_init(
        DOMAIN,
        data=dhcp.DhcpServiceInfo(
            hostname="podpoint-245EBE000001",
            ip="192.168.1.201",
            macaddress="245ebe000001",
        ),
        context={"source": config_entries.SOURCE_DHCP},
    )
    assert aborted["type"] == FlowResultType.ABORT
    assert aborted["reason"] == "already_configured"


@pytest.mark.parametrize(
    "exception,expected_name",
    [
        (ApiServerError(503, "SECRET_BODY"), "ApiServerError"),
        (APIError("SECRET_BODY", status=500), "APIError"),
    ],
)
async def test_api_error_in_login_reports_cannot_connect(
    hass, caplog, exception, expected_name
):
    """Any APIError (after auth/session/MFA) maps to cannot_connect and logs safely."""
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(
        "podpointclient.client.PodPointClient.async_credentials_verified",
        side_effect=exception,
    ):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], MOCK_CONFIG
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert (
        f"Could not connect to Pod Point: {expected_name} (HTTP status {exception.status})"
        in caplog.text
    )
    assert "SECRET_BODY" not in caplog.text
    assert MOCK_CONFIG[CONF_PASSWORD] not in caplog.text


@pytest.mark.parametrize("refresh_token", ["fresh-token", "", None])
async def test_refresh_token_persisted_across_setup_reauth_reconfigure(
    hass, refresh_token
):
    """Non-empty refresh tokens are saved on setup, reauth, and reconfigure."""

    def make_client(**kwargs):
        client = MagicMock()
        client.email = kwargs["username"]
        client.password = kwargs["password"]
        client.auth.refresh_token = refresh_token
        client.async_credentials_verified = AsyncMock(return_value=True)
        return client

    expected = {**MOCK_CONFIG}
    if refresh_token:
        expected[CONF_REFRESH_TOKEN] = refresh_token

    with patch(
        "custom_components.pod_point.config_flow.PodPointClient",
        side_effect=make_client,
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        created = await hass.config_entries.flow.async_configure(
            flow["flow_id"], MOCK_CONFIG
        )

    assert created["type"] == FlowResultType.CREATE_ENTRY
    assert created["data"] == expected

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_CONFIG, CONF_REFRESH_TOKEN: "old-token"},
        unique_id=MOCK_CONFIG[CONF_EMAIL],
    )
    entry.add_to_hass(hass)

    with patch(
        "custom_components.pod_point.config_flow.PodPointClient",
        side_effect=make_client,
    ):
        entry.async_start_reauth(hass)
        await hass.async_block_till_done()
        reauth = hass.config_entries.flow.async_progress()[0]
        reauth = await hass.config_entries.flow.async_configure(reauth["flow_id"], {})
        reauth = await hass.config_entries.flow.async_configure(
            reauth["flow_id"], MOCK_CONFIG
        )
    assert reauth["reason"] == "reauth_successful"
    assert dict(entry.data) == expected

    with patch(
        "custom_components.pod_point.config_flow.PodPointClient",
        side_effect=make_client,
    ):
        reconf = await entry.start_reconfigure_flow(hass)
        reconf = await hass.config_entries.flow.async_configure(
            reconf["flow_id"], MOCK_CONFIG
        )
    assert reconf["reason"] == "reconfigure_successful"
    assert dict(entry.data) == expected


async def test_reauth_on_loaded_entry_logs_no_update_listener_warning(hass, caplog):
    """Reauthenticating a loaded entry with an update listener logs no report_usage warning."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_CONFIG, CONF_REFRESH_TOKEN: "old-token"},
        unique_id=MOCK_CONFIG[CONF_EMAIL],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    entry.add_update_listener(AsyncMock())
    await hass.async_block_till_done()

    client = MagicMock()
    client.email = MOCK_CONFIG[CONF_EMAIL]
    client.password = "new-password"
    client.auth.refresh_token = "fresh-token"
    client.async_credentials_verified = AsyncMock(return_value=True)

    caplog.clear()
    with patch(
        "custom_components.pod_point.config_flow.PodPointClient",
        return_value=client,
    ):
        entry.async_start_reauth(hass)
        await hass.async_block_till_done()
        reauth = hass.config_entries.flow.async_progress()[0]
        reauth = await hass.config_entries.flow.async_configure(reauth["flow_id"], {})
        reauth = await hass.config_entries.flow.async_configure(
            reauth["flow_id"],
            {CONF_EMAIL: client.email, CONF_PASSWORD: client.password},
        )
        await hass.async_block_till_done()

    assert reauth["reason"] == "reauth_successful"
    assert "update listener" not in caplog.text
