"""
Data coordinator for pod point client
"""

import asyncio
import logging
import math
import traceback
from collections.abc import Awaitable, Coroutine, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from podpointclient.charge import Charge
from podpointclient.client import PodPointClient
from podpointclient.errors import (
    ApiConnectionError,
    APIError,
    ApiServerError,
    ApiTimeoutError,
    AuthError,
    ChargeOverrideValidationError,
    SessionError,
    SignInError,
)
from podpointclient.pod import Firmware, Pod
from podpointclient.schedule import Schedule
from podpointclient.user import User

from .const import DOMAIN, LIMITED_POD_INCLUDES
from .schedule import (
    async_load_time_zone,
    deserialize_schedules,
    next_availability_change,
    serialize_schedules,
)

_LOGGER: logging.Logger = logging.getLogger(__name__)

type PodPointConfigEntry = ConfigEntry[PodPointDataUpdateCoordinator]

# Added in Home Assistant 2026.12, which logs these at info rather than error
UpdateFailedUnreachable: type[UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", UpdateFailed
)
# Repair issues can belong to a config entry from Home Assistant 2026.11
ISSUES_HAVE_CONFIG_ENTRY = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 11)

# How long the last values are kept while Pod Point refuse requests
BLOCK_LIMIT = timedelta(minutes=15)
# The longest wait asked for by Pod Point which is followed, in case it is nonsense
MAX_BLOCK_WAIT = timedelta(days=1)

SAVED_SCHEDULES_STORAGE_VERSION = 1


def saved_schedules_storage_key(entry_id: str) -> str:
    """Return the storage key for saved manual schedules."""
    return f"{DOMAIN}.{entry_id}.saved_schedules"


def failure_reason(exception: Exception) -> str:
    """Say why Pod Point could not be used, for the log and error messages.

    Never uses the exception's text, which can hold URLs and response bodies.
    """
    status = getattr(exception, "status", None)
    if isinstance(exception, ApiServerError):
        return f"server error {status}"
    if isinstance(exception, (TimeoutError, ApiTimeoutError)):
        return "timed out"
    if isinstance(exception, (ApiConnectionError, aiohttp.ClientError)):
        return "connection failed"
    if isinstance(exception, SignInError):
        return f"unexpected reply when signing in, status {status}"
    return f"unexpected reply, status {status}"


def _is_blocked(exception: Exception) -> bool:
    """Has Pod Point asked us to stop sending requests?"""
    return isinstance(exception, ApiServerError) and exception.status in (403, 429)


class PodPointDataUpdateCoordinator(DataUpdateCoordinator[list[Pod]]):
    """Class to manage fetching data from the API."""

    _firmware_refresh_interval = 5  # How many refreshes between a firmware update call
    _max_charge_update_pages = 10  # Pages to try before fetching all charges instead

    def __init__(
        self,
        hass: HomeAssistant,
        client: PodPointClient,
        scan_interval: timedelta,
        config_entry: PodPointConfigEntry | None = None,
    ) -> None:
        """Initialize."""
        self.api: PodPointClient = client
        self.platforms: list[str] = []
        self.pods: list[Pod] = []
        # PPID to device identifier, as settled by the device registry migration
        self.device_identifiers: dict[str, str] = {}
        # The account's pods no longer match ours, so none may be commanded
        self.pods_unconfirmed = False
        # Pods left out of the last response, which are kept until confirmed gone
        self.missing_pod_ids: set[int | None] = set()
        # Pods whose device was deleted, so entities are recreated if they return
        self.forgotten_pod_ids: set[int | None] = set()
        # Successful refreshes in a row which each device or pod has been absent
        # from. Setup replaces this with one which outlives reloads.
        self.absences: dict[str, int] = {}
        # Cancels the update due when charging next becomes available or unavailable
        self._cancel_boundary: CALLBACK_TYPE | None = None
        self.home_charges: list[Charge] = []
        # The newest few charges from any location, to help explain what is counted
        self.recent_charges: list[Charge] = []
        # Every charge fetched, from any location, and whether it was marked as home
        self._fetched_charges: dict[int, bool] = {}
        self.unmatched_charge_count = 0  # Home charges which match none of our pods
        self.charges_perpage_all = (
            500  # When we are fetching all charges (new pod, or first launch)
        )
        self.charges_perpage_update = (
            3  # Fetching an update, unlikely to change from poll to poll by more than 1
        )
        self.pod_dict: dict[int | None, Pod] | None = None
        self.online: bool | None = None
        self.firmware_refresh = 1  # Initial refresh will be a firmware refresh too, ensuring we pull firmware for all pods at startup
        self.user: User | None = None
        # Requests the poll can do without, which are currently failing
        self._failing_requests: set[str] = set()
        # Pods which Pod Point said are not Pod Home, so are only checked now and then
        self._not_pod_home: set[int | None] = set()
        # Pods which have been Pod Home, so are always checked
        self._pod_home_ids: set[int | None] = set()
        # Replies in a row, by pod id, saying that the pod is not Pod Home
        self._not_pod_home_replies: dict[int | None, int] = {}
        # False until the history can be trusted, so totals are not reported as zero
        self.charges_loaded = False
        self._empty_histories = 0
        self._charges_fetched = False
        # Old charges which never ended, so are no longer paged back to
        self._stale_open_ids: set[int | None] = set()
        self._full_history_at: datetime | None = None
        # Set by each successful poll, until absences have been counted for it
        self.uncounted_response = False
        self._full_poll_at: datetime | None = None
        # When Pod Point started refusing requests, and when they said to try again
        self._blocked_since: datetime | None = None
        self._blocked_until: datetime | None = None
        self._newest_charge_id: int | None = None  # From any location, to page back to
        # When each pod, by id, was last sent a command
        self.command_sent_at: dict[int | None, datetime] = {}
        # Tasks currently running a post-command refresh
        self._command_check_tasks: set[asyncio.Task[Any]] = set()
        # Pods whose manual schedules should be refreshed even on a quick poll
        self._refresh_manual_schedules: set[int | None] = set()
        self._saved_schedules_store: Store[dict[str, list[dict[str, Any]]]] | None = (
            Store(
                hass,
                SAVED_SCHEDULES_STORAGE_VERSION,
                saved_schedules_storage_key(config_entry.entry_id),
            )
            if config_entry is not None
            else None
        )
        self._saved_schedules: dict[str, list[dict[str, Any]]] | None = None

        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=scan_interval,
        )

    async def _async_update_data(self) -> list[Pod]:
        """Update data via library."""
        if self._blocked_until is not None and dt_util.utcnow() < self._blocked_until:
            return self.data

        try:
            _LOGGER.debug("Updating pods and charges")
            task = asyncio.current_task()
            is_command_check = task is not None and task in self._command_check_tasks
            new_pods: list[Pod] = []
            self.pod_dict = None

            # Pod Point block accounts which send too many requests, so with recent data
            # the check after a command only fetches what a command can change
            after_command = (
                is_command_check
                and self._full_poll_at is not None
                and self.update_interval is not None
                and dt_util.utcnow() - self._full_poll_at < self.update_interval / 2
            )
            quick = after_command and self.last_update_success and self.charges_loaded

            new_pods = await self.__async_update_pods()

            _LOGGER.debug(
                "=== POD UPDATE ===\nFound Pods: %s\nPrevious Pods: %s",
                len(new_pods),
                len(self.pods),
            )

            # Key internal maps by pod.id; charge matching uses pod.unit_id separately
            new_pods_by_id = self.__group_pods_by_id(pods=new_pods)

            new_pods, new_pods_by_id = await self.__async_group_pods(
                new_pods, new_pods_by_id
            )

            new_pods_by_id = self.__group_pods_by_id(pods=new_pods)

            # Some things change rarely, so are only fetched every few refreshes
            if not quick:
                self.firmware_refresh -= 1
            slow_poll = not quick and self.firmware_refresh <= 0
            if slow_poll:
                self.firmware_refresh = self._firmware_refresh_interval

            if slow_poll or (self.user is None and not quick):
                fetched, user = await self.__async_optional(
                    "account", None, self.api.async_get_user(includes=["account"])
                )
                if fetched:
                    self.user = user

            # Fetch firmware data for pods, if it is needed
            if slow_poll:
                new_pods_by_id = await self.__async_refresh_firmware(
                    new_pods, new_pods_by_id
                )

            # Fetch connection status data for pods
            new_pods_by_id = await self.__async_update_pod_connection_status(
                new_pods_by_id, slow_poll, quick, after_command
            )

            pods = list(new_pods_by_id.values())
            pods_by_unit_id: dict[int | None, Pod] = {
                pod.unit_id: pod for pod in pods if pod.unit_id is not None
            }
            self.pod_dict = pods_by_unit_id

            # Determine if we should fetch for all charges, or just the most recent for a user.
            should_fetch_all_charges = self.__should_fetch_all_charges(
                new_pods=new_pods
            )

            # Fetch a list of new charges
            charge_result: tuple[list[Charge], bool, int | None] | None
            if quick:
                charge_result = ([], False, self._newest_charge_id)
            else:
                # Without any history there are no totals to keep, so the poll must fail
                _, charge_result = await self.__async_optional(
                    "charges",
                    None,
                    self.__fetch_home_charges(
                        set(pods_by_unit_id), all_charges=should_fetch_all_charges
                    ),
                    required=not self._charges_fetched,
                )
            if charge_result is None:
                self._empty_histories = 0
                charge_result = ([], False, self._newest_charge_id)
            self._charges_fetched = True
            new_charges, is_full_history, newest_charge_id = charge_result

            # We will filter out any of the new charges from the existing list. This will
            # ensure any overlap is not duplicated.
            new_charge_ids: set[int | None] = {charge.id for charge in new_charges}
            # A full history replaces what we had, so removed charges are dropped
            previous_charges = [] if is_full_history else self.home_charges
            combined_home_charges: list[Charge] = new_charges + [
                charge for charge in previous_charges if charge.id not in new_charge_ids
            ]
            # A charge created while we were paging can be returned twice
            seen_ids: set[int] = set()
            combined_home_charges = [
                charge
                for charge in combined_home_charges
                if charge.id is None
                or not (charge.id in seen_ids or seen_ids.add(charge.id))  # type: ignore[func-returns-value]
            ]

            _LOGGER.debug(
                "=== CHARGE UPDATE ===\nShould get all charges: %s\nPrevious Charges: %s\n\
Updated Charges: %s\nCombined Charges: %s",
                should_fetch_all_charges,
                len(self.home_charges),
                len(new_charges),
                len(combined_home_charges),
            )

            # Store charges for next refresh
            self.home_charges = combined_home_charges

            # Create a dictionary so that we can track the last charge for each
            # pod, used o calculate the cost of the last charge
            last_completed_charges_dict: dict[int | None, Charge | None] = {}

            unmatched_charge_count = 0
            for charge in combined_home_charges:
                unit_id = charge.pod.id
                pod = pods_by_unit_id.get(unit_id)

                if pod is None:
                    unmatched_charge_count += 1
                    continue

                pod.charges.append(charge)
                pod.total_kwh = pod.total_kwh + (charge.kwh_used or 0)
                # Not duration, which is how many minutes the car was plugged in for. Only
                # some old charges have no charging time
                pod.total_charge_seconds = pod.total_charge_seconds + (
                    charge.charging_duration.raw or 0
                )

                charge_cost = charge.energy_cost or 0
                pod.total_cost = pod.total_cost + charge_cost

                # If this charge has an end (is not currently active)
                if charge.ends_at is not None:
                    # If either there is no 'last charge' for this pod, or this charge
                    # is more recent than the last one we found, set the last charge
                    # cost and update our dictionary
                    previous = last_completed_charges_dict.get(pod.id)
                    if (
                        previous is None
                        or previous.ends_at is None
                        or charge.ends_at > previous.ends_at
                    ):
                        last_completed_charges_dict[pod.id] = charge
                        pod.last_charge_cost = charge.energy_cost
                elif len(pod.charges) == 1:
                    # Only the latest charge can be current, older open ones are stale
                    pod.current_kwh = charge.kwh_used or 0.0

            self.__set_pods(pods)
            # Only move on once the refresh has succeeded, so nothing is skipped
            self._newest_charge_id = newest_charge_id
            self.unmatched_charge_count = unmatched_charge_count

            self.online = True
            if self._blocked_since is not None:
                # After longer than the limit, Home Assistant logs the recovery itself
                if self.last_update_success:
                    _LOGGER.info("Pod Point are accepting requests again")
                self._blocked_since = self._blocked_until = None
            # Several commands in a row say little about how long a pod has been missing
            self.uncounted_response = not after_command
            if not quick:
                self._full_poll_at = dt_util.utcnow()

            return self.pods  # sets coordinator.data

        except UpdateFailed:
            raise

        # The coordinator logs once when updates start failing, and once on recovery.
        # Exception text can hold URLs and response bodies, so only the type is shown.
        # Home Assistant adds the text to its debug log, once podpointclient has redacted it
        except (AuthError, SessionError) as exception:
            _LOGGER.debug("Recommending re-auth: %s", type(exception).__name__)

            # The account may have been deleted since, so there is nothing to sign in to
            if self._shutdown_requested:
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="auth_failed"
                ) from exception

            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from exception

        # Pod Point could not be reached, or reported a temporary server error
        except (ApiConnectionError, aiohttp.ClientError, TimeoutError) as exception:
            if self.__keep_data_while_blocked(exception):
                return self.data

            self.online = False
            # Waiting longer than asked is fine, but never poll sooner than usual.
            # Before the first success, Home Assistant retries setup sooner anyway
            retry_after = getattr(exception, "retry_after", None)
            if (
                cast(list[Pod] | None, self.data) is not None
                and retry_after is not None
                and self.update_interval is not None
                and retry_after <= self.update_interval.total_seconds()
            ):
                retry_after = None

            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"reason": failure_reason(exception)},
                retry_after=retry_after,
            ) from exception

        # APIError is a response which is not JSON or is malformed. Auth errors are
        # subclasses of it, so they are handled above.
        except APIError as exception:
            self.online = False

            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"reason": failure_reason(exception)},
            ) from exception

        except Exception as exception:  # noqa: BLE001
            # Without the message, which can hold personal details
            _LOGGER.debug(
                "Unexpected error from Pod Point (%s)\n%s",
                type(exception).__name__,
                "".join(traceback.format_tb(exception.__traceback__)),
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="unexpected_error",
                translation_placeholders={"error": type(exception).__name__},
            ) from None  # Home Assistant logs the cause, with its message

    def __rate_limited_error(self, retry_after: float | None = None) -> Exception:
        """Tell the user when to try a command again, if Pod Point have said."""
        if self._blocked_until is not None:
            retry_after = (self._blocked_until - dt_util.utcnow()).total_seconds()
        if not retry_after:
            return HomeAssistantError(
                translation_domain=DOMAIN, translation_key="rate_limited"
            )

        wait = min(max(retry_after, 1), MAX_BLOCK_WAIT.total_seconds())
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="rate_limited_retry",
            translation_placeholders={"seconds": str(math.ceil(wait))},
        )

    def __keep_data_while_blocked(self, exception: Exception) -> bool:
        """Should the last values be kept, as Pod Point are only limiting requests?

        Not once they have refused for longer than the limit, nor if there are no current
        values to keep. If they say when to try again, the values are kept until then,
        however long that is, and only given up if they still refuse.
        """
        self._blocked_until = None
        if not _is_blocked(exception):
            return False

        now = dt_util.utcnow()
        started = self._blocked_since is None
        if self._blocked_since is None:
            self._blocked_since = now

        if cast(list[Pod] | None, self.data) is None or not self.last_update_success:
            return False

        if now - self._blocked_since > BLOCK_LIMIT:
            return False

        retry_after = getattr(exception, "retry_after", None)
        if retry_after:
            # Limited first, as the time asked for can be too long for a date
            wait = min(retry_after, MAX_BLOCK_WAIT.total_seconds())
            self._blocked_until = now + timedelta(seconds=wait)
        if started:
            _LOGGER.info(
                "Pod Point are limiting requests (%s), so the last values are kept",
                failure_reason(exception),
            )
        return True

    @callback
    def async_update_listeners(self) -> None:
        """Update the entities, and again once a schedule or boost starts or ends."""
        super().async_update_listeners()
        self.__cancel_boundary_update()

        if not self.last_update_success:
            return

        now = dt_util.utcnow()
        changes = [
            change
            for pod in self.data or []
            if (change := next_availability_change(pod, now)) is not None
        ]
        # A reload can shut us down while a refresh is still finishing
        if changes and not self._shutdown_requested:
            self._cancel_boundary = async_track_point_in_utc_time(
                self.hass,
                HassJob(self.__async_boundary_reached, cancel_on_shutdown=True),
                min(changes),
            )

    @callback
    def __async_boundary_reached(self, _: datetime) -> None:
        self._cancel_boundary = None
        self.async_update_listeners()

    @callback
    def __cancel_boundary_update(self) -> None:
        if self._cancel_boundary is not None:
            self._cancel_boundary()
            self._cancel_boundary = None

    async def async_shutdown(self) -> None:
        """Stop updating."""
        self.__cancel_boundary_update()
        await super().async_shutdown()

    @staticmethod
    def _saved_schedule_key(pod: Pod) -> str:
        return pod.ppid or str(pod.id)

    async def _async_load_saved_schedules(self) -> dict[str, list[dict[str, Any]]]:
        """Load and cache saved schedules from storage."""
        if self._saved_schedules is None:
            loaded = (
                await self._saved_schedules_store.async_load()
                if self._saved_schedules_store is not None
                else None
            )
            self._saved_schedules = loaded if isinstance(loaded, dict) else {}
        return self._saved_schedules

    async def async_get_saved_schedules(self, pod: Pod) -> list[Schedule] | None:
        """Return saved schedules for a pod, or None if none are stored."""
        data = await self._async_load_saved_schedules()
        items = data.get(self._saved_schedule_key(pod))
        if not isinstance(items, list):
            return None
        schedules = deserialize_schedules(items)
        return schedules or None

    async def async_save_schedules(
        self, pod: Pod, schedules: Sequence[Schedule]
    ) -> None:
        """Persist a snapshot of the pod's schedules."""
        serialized = serialize_schedules(schedules)
        if not serialized:
            return
        data = await self._async_load_saved_schedules()
        data[self._saved_schedule_key(pod)] = serialized
        if self._saved_schedules_store is not None:
            await self._saved_schedules_store.async_save(data)

    async def async_clear_saved_schedules(self, pod: Pod) -> None:
        """Remove any saved schedule snapshot for a pod."""
        data = await self._async_load_saved_schedules()
        key = self._saved_schedule_key(pod)
        if key in data:
            data.pop(key)
            if self._saved_schedules_store is not None:
                await self._saved_schedules_store.async_save(data)

    async def async_send_command[T](self, command: Awaitable[T]) -> T:
        """Await a command sent to Pod Point, raising errors suitable for the user."""
        # Sending it anyway could make Pod Point block us for longer
        if self._blocked_until is not None and dt_util.utcnow() < self._blocked_until:
            if isinstance(command, Coroutine):
                command.close()
            raise self.__rate_limited_error()

        try:
            return await command
        except asyncio.CancelledError:
            # The script was stopped. The change may still have been made, so check
            if not self.hass.is_stopping and not self._shutdown_requested:
                self.hass.async_create_task(self.async_request_refresh())
            raise
        except (AuthError, SessionError) as exception:
            if self.config_entry is not None and not self._shutdown_requested:
                self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from exception
        except (
            ApiConnectionError,
            SignInError,
            aiohttp.ClientError,
            TimeoutError,
        ) as exception:
            # The change may still have been made, so check. After a SignInError, by an
            # earlier request of the same command
            if _is_blocked(exception):
                self.__keep_data_while_blocked(exception)
                raise self.__rate_limited_error(
                    getattr(exception, "retry_after", None)
                ) from exception
            await self.__async_uncancelled(self.async_request_refresh())
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"reason": failure_reason(exception)},
            ) from exception
        except ChargeOverrideValidationError as exception:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_rejected"
            ) from exception
        except APIError as exception:
            # An error with a success status is an unreadable reply, not a rejection
            unreadable = exception.status is not None and 200 <= exception.status < 300
            if not unreadable:
                _LOGGER.warning(
                    "Pod Point rejected command (%s): %s",
                    exception.status,
                    failure_reason(exception),
                )
            else:
                _LOGGER.debug(
                    "Unreadable Pod Point reply (%s): %s",
                    exception.status,
                    type(exception).__name__,
                )
                await self.__async_uncancelled(self.async_request_refresh())
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect" if unreadable else "command_rejected",
                translation_placeholders=(
                    {"reason": failure_reason(exception)} if unreadable else None
                ),
            ) from exception

    async def async_command_sent(
        self, pod: Pod, *, refresh_schedules: bool = False
    ) -> None:
        """Show the pod as pending until it next reports in, and check on it."""
        self.command_sent_at[pod.id] = dt_util.utcnow()
        if refresh_schedules:
            self._refresh_manual_schedules.add(pod.id)
        try:
            await self.__async_uncancelled(self.__async_check_command())
        finally:
            if refresh_schedules:
                self._refresh_manual_schedules.discard(pod.id)

    async def async_finish_command(
        self,
        pod: Pod,
        accepted: bool,
        rejection_key: str,
        *,
        refresh_schedules: bool = False,
    ) -> None:
        """Refresh after a command, and raise if Pod Point rejected it."""
        # Refresh even if unconfirmed, as the change may still have been made
        if refresh_schedules:
            await self.async_command_sent(pod, refresh_schedules=True)
        else:
            await self.async_command_sent(pod)

        if not accepted:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=rejection_key
            )

    async def __async_check_command(self) -> None:
        # Straight away, as Home Assistant skips the next command of a script without an
        # error if its entity still looks unavailable. A requested refresh can wait 10s
        task = asyncio.current_task()
        if task is not None:
            self._command_check_tasks.add(task)
        try:
            await self.async_refresh()
        finally:
            if task is not None:
                self._command_check_tasks.discard(task)

    async def __async_uncancelled(self, refresh: Coroutine[Any, Any, None]) -> None:
        """Finish a refresh even if the script which is waiting for it is stopped.

        Otherwise every entity would be unavailable until the next poll.
        """
        await asyncio.shield(self.hass.async_create_task(refresh))

    async def __async_optional[T](
        self,
        what: str,
        pod: Pod | None,
        request: Awaitable[T],
        required: bool = False,
    ) -> tuple[bool, T | None]:
        """Await a request which the poll can do without, saying if it succeeded.

        Authentication errors, and being told to stop, still fail the poll. So does any
        error if the request is required, as there is no earlier value to keep.
        """
        key = what if pod is None else f"{what}:{pod.id}"
        try:
            result = await request
        except (AuthError, SessionError):
            raise
        except (APIError, aiohttp.ClientError, TimeoutError) as exception:
            if required or _is_blocked(exception):
                raise
            if key not in self._failing_requests:
                self._failing_requests.add(key)
                _LOGGER.warning(
                    "Could not fetch %s from Pod Point: %s",
                    what,
                    failure_reason(exception),
                )
            return (False, None)

        if key in self._failing_requests:
            self._failing_requests.remove(key)
            _LOGGER.info("Fetching %s from Pod Point recovered", what)
        return (True, result)

    def __group_pods_by_id(
        self, pods: list[Pod] | None = None
    ) -> dict[int | None, Pod]:
        """Return pods keyed by their pod id."""
        if pods is None:
            pods = self.pods
        return {pod.id: pod for pod in pods}

    def __set_pods(self, present_pods: list[Pod]) -> None:
        """Store the refreshed pods, keeping any missing ones in their place."""
        self.pods_unconfirmed = False
        present = {pod.id: pod for pod in present_pods}
        if cast(list[Pod] | None, self.data) is None:
            self.pods = present_pods
        else:
            # Entities refer to pods by position, so the order must not change
            self.pods = [present.get(pod.id, pod) for pod in self.pods]

        self.missing_pod_ids = {pod.id for pod in self.pods} - set(present)

    @property
    def charge_counts(self) -> dict[str, int]:
        """How many charges there are, to help explain any which are not counted."""
        return {
            "fetched": len(self._fetched_charges),
            "home": sum(self._fetched_charges.values()),
            "home_not_matched_to_a_pod": self.unmatched_charge_count,
        }

    @property
    def present_pods(self) -> list[Pod]:
        """The pods which were in the last successful response."""
        return [pod for pod in self.data or [] if pod.id not in self.missing_pod_ids]

    async def __fetch_home_charges(
        self, unit_ids: set[int | None], all_charges: bool = True
    ) -> tuple[list[Charge], bool, int | None]:
        """Fetch either all charges for a user, or progressively paginate until you have the latest
        set of charges. Filtered to only include 'home' charges.

        Also returns whether the list is the complete history, and the newest charge id.
        """
        charges: list[Charge] = []

        # With no known charge to page back to, we have to fetch everything
        if self._newest_charge_id is None:
            all_charges = True

        # Fetch charges until we reach the newest one we have seen, and any which were
        # still in progress, to reduce load on the Pod Point servers
        # An open charge which is not the latest for its pod is stale, and ignored
        latest_by_pod: dict[int | None, Charge] = {}
        for charge in self.home_charges:
            latest_by_pod.setdefault(charge.pod.id, charge)
        open_ids = {
            charge.id
            for unit_id, charge in latest_by_pod.items()
            if unit_id in unit_ids and charge.ends_at is None and charge.id is not None
        }
        wanted_ids = {self._newest_charge_id} | (open_ids - self._stale_open_ids)

        # One taken to be stuck may only be a long charge, so check on it once a day
        now = datetime.now(UTC)
        if open_ids & self._stale_open_ids and (
            self._full_history_at is None
            or now - self._full_history_at >= timedelta(days=1)
        ):
            # Even if it fails, so that new charges are still fetched until tomorrow
            self._full_history_at = now
            all_charges = True

        page = 1
        while not all_charges and wanted_ids:
            # A charge we know about may have been removed from the account. Rather
            # than paging through the whole history, fetch it all in one go.
            if page > self._max_charge_update_pages:
                all_charges = True
                break

            page_charges = await self.api.async_get_charges(
                perpage=self.charges_perpage_update, page=page
            )

            if len(page_charges) == 0:
                all_charges = True
                break

            charges.extend(charge for charge in page_charges if charge.id is not None)
            wanted_ids -= {charge.id for charge in page_charges}
            page += 1

        if all_charges:
            charges = [
                charge
                for charge in await self.api.async_get_all_charges(
                    perpage=self.charges_perpage_all
                )
                if charge.id is not None
            ]

        # As with the home charges, an empty response does not replace what we have
        if all_charges and charges:
            self._fetched_charges = {}
            self._full_history_at = now
            # An old charge still open with a page of newer ones is taken to be stuck
            old = now - timedelta(days=7)
            self._stale_open_ids = {
                charge.id
                for charge in charges[self.charges_perpage_update :]
                if charge.ends_at is None
                and (charge.starts_at is None or charge.starts_at < old)
            }

        if charges:
            self.charges_loaded = True
        elif all_charges:
            # Two in a row, and it is a new account with no history
            self._empty_histories += 1
            self.charges_loaded = self.charges_loaded or self._empty_histories >= 2

        # As below, an empty response does not replace what we have
        if charges:
            merged: dict[int, Charge] = {}
            for charge in charges + ([] if all_charges else self.recent_charges):
                if charge.id is not None:
                    merged.setdefault(charge.id, charge)
            self.recent_charges = list(merged.values())[:3]

        self._fetched_charges.update(
            (charge.id, charge.location.home is True)
            for charge in charges
            if charge.id is not None
        )

        home_charges: list[Charge] = list(
            filter(lambda charge: charge.location.home is True, charges)
        )

        # Charges are returned newest first
        newest_charge_id = next(
            (charge.id for charge in charges if charge.id is not None),
            self._newest_charge_id,
        )

        # An empty response is not trusted to replace the history we already have
        return (home_charges, all_charges and len(charges) > 0, newest_charge_id)

    def __should_fetch_all_charges(self, new_pods: list[Pod]) -> bool:
        """Given a list of new pods, should we query for all charges on a users account,
        or just the most recent"""
        # A pod which is temporarily missing does not need the history again
        return not {pod.id for pod in new_pods} <= {pod.id for pod in self.pods}

    def __combine_pods(self, new_pods_by_id: dict[int | None, Pod]) -> list[Pod]:
        """Given a new set of pods, combine them with the existing pod data to create a new list"""
        new_pods: list[Pod] = []

        for previous_pod in self.pods:
            new_pod = new_pods_by_id.get(previous_pod.id)
            if new_pod is None:  # Temporarily missing
                continue
            new_pod.price = previous_pod.price
            new_pod.model = previous_pod.model
            new_pod.unit_connectors = previous_pod.unit_connectors
            new_pod.firmware = previous_pod.firmware

            new_pods.append(new_pod)

        return new_pods

    def __pods_need_reload(self, new_pods: list[Pod]) -> bool:
        """Is there a pod without entities, or nothing at all where there were pods?"""
        known = {pod.id for pod in self.pods} - self.forgotten_pod_ids
        return bool(self.pods and not new_pods) or any(
            pod.id not in known for pod in new_pods
        )

    def __process_repair_notification(
        self, hass: HomeAssistant, firmware: Firmware, pod: Pod
    ) -> None:
        # The account may have been deleted since, along with its notices
        if self._shutdown_requested or not pod.ppid:
            return

        if firmware.update_available:
            # Home Assistant removes the issue along with the config entry
            entry_kwargs: dict[str, Any] = {}
            if ISSUES_HAVE_CONFIG_ENTRY and self.config_entry is not None:
                entry_kwargs["config_entry_id"] = self.config_entry.entry_id

            ir.async_create_issue(
                hass,
                DOMAIN,
                f"firmware_update_{pod.ppid}",
                is_fixable=False,
                is_persistent=False,
                learn_more_url="https://pod-point.com/electric-car-news",
                severity=ir.IssueSeverity.WARNING,
                translation_key="firmware_update",
                translation_placeholders={"ppid": str(pod.ppid)},
                **entry_kwargs,
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, f"firmware_update_{pod.ppid}")

    async def __async_update_pods(self) -> list[Pod]:
        # Should we get a limited set of data (subsiquent refreshes)
        if len(self.pods) > 0:
            _LOGGER.debug("Existing pods found, performing a limited data pull")
            return await self.api.async_get_all_pods(includes=LIMITED_POD_INCLUDES)
        _LOGGER.debug("No existing pods found, performing a full data pull")
        return await self.api.async_get_all_pods()

    async def __async_group_pods(
        self, new_pods: list[Pod], new_pods_by_id: dict[int | None, Pod]
    ) -> tuple[list[Pod], dict[int | None, Pod]]:
        # Attempt to update our new pods with additional data from the existing pods.
        # This allows us to query less data each refresh, kinder on the Pod Point APIs.
        if (
            cast(list[Pod] | None, self.data) is None
        ):  # First run, we already have the full data
            return (new_pods, new_pods_by_id)

        if self.__pods_need_reload(new_pods=new_pods):
            # Entities refer to pods by position, so they must be recreated. Keep the
            # existing data in place until the reload has happened. An empty list is
            # not reloaded, as there would be nothing to create entities from.
            if (
                new_pods
                and self.config_entry is not None
                and not self._shutdown_requested
            ):
                # The reload's first refresh may differ, so start counting again
                self.absences.clear()
                self.hass.config_entries.async_schedule_reload(
                    self.config_entry.entry_id
                )
            self.pods_unconfirmed = True
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="pods_changed"
            )

        # Created an updated list of pods combining old and new data
        _LOGGER.debug("Combining new and old pods")
        new_pods = self.__combine_pods(new_pods_by_id=new_pods_by_id)
        new_pods_by_id = self.__group_pods_by_id(pods=new_pods)

        return (new_pods, new_pods_by_id)

    async def __async_refresh_firmware(
        self, new_pods: list[Pod], new_pods_by_id: dict[int | None, Pod]
    ) -> dict[int | None, Pod]:
        _LOGGER.debug("=== FIRMWARE STATUS UPDATE ===")

        for pod in new_pods:
            fetched, pod_firmwares = await self.__async_optional(
                "firmware", pod, self.api.async_get_firmware(pod=pod)
            )
            # The firmware from the last refresh was already carried over
            if not fetched or pod_firmwares is None:
                continue

            if len(pod_firmwares) <= 0:
                _LOGGER.warning("Unable to retrieve firmware information for pod")
            else:
                for firmware in pod_firmwares:
                    self.__process_repair_notification(
                        hass=self.hass, firmware=firmware, pod=pod
                    )

                    # Populate the firmware of the pod
                    pod.firmware = firmware
                    new_pods_by_id[pod.id] = pod

        return new_pods_by_id

    async def __async_update_pod_connection_status(
        self,
        new_pods_by_id: dict[int | None, Pod],
        slow_poll: bool,
        quick: bool,
        after_command: bool,
    ) -> dict[int | None, Pod]:
        _LOGGER.debug("=== POD CONNECTION STATUS UPDATE ===")

        previous_pods = {pod.id: pod for pod in self.pods}

        # flat_pods = [item for row in new_pods_by_id.values() for item in row]
        # Fetch connection status for each pod. Anything which cannot be fetched
        # keeps what this pod had before.
        for pod in new_pods_by_id.values():
            previous = previous_pods.get(pod.id)
            fetched, connectivity_status = False, None
            if previous is None or not quick:
                fetched, connectivity_status = await self.__async_optional(
                    "connectivity status",
                    pod,
                    self.api.async_get_connectivity_status(pod=pod),
                )

            if not fetched and previous is not None:
                pod.connectivity_status = previous.connectivity_status
                pod.last_message_at = previous.last_message_at
                pod.charging_state = previous.charging_state
                pod.offering_energy = previous.offering_energy
            elif connectivity_status is not None:
                pod.connectivity_status = connectivity_status
                pod.last_message_at = connectivity_status.last_message_at
                pod.charging_state = connectivity_status.charging_state
                pod.offering_energy = connectivity_status.offering_energy

                if pod.charging_state is not None:
                    pod.charging_state = pod.charging_state.lower().replace("_", "-")

            if slow_poll or pod.id not in self._not_pod_home:
                await self.__async_update_smart_charging(pod, previous, after_command)

            # Pod Home status changed since setup, so entities need to be recreated
            if (
                previous is not None
                and previous.is_pod_home != pod.is_pod_home
                and self.config_entry is not None
                and not self._shutdown_requested
            ):
                self.hass.config_entries.async_schedule_reload(
                    self.config_entry.entry_id
                )

            if pod.is_pod_home:

                fetched, override = await self.__async_optional(
                    "charge override",
                    pod,
                    self.api.async_get_charger_charge_overrides(pod=pod),
                    required=previous is None,
                )
                if not fetched and previous is not None:
                    override = previous.charge_override
                pod.charge_override = override

                schedules = None
                if (
                    previous is None
                    or not quick
                    or pod.id in self._refresh_manual_schedules
                ):
                    _, schedules = await self.__async_optional(
                        "manual schedules",
                        pod,
                        self.api.async_get_manual_schedules(pod=pod),
                        required=previous is None,
                    )
                if schedules is None:
                    schedules = previous.manual_schedules if previous else []
                pod.manual_schedules = schedules

            # Ready for the schedule sensors
            await async_load_time_zone(pod)

            new_pods_by_id[pod.id] = pod

        return new_pods_by_id

    async def __async_update_smart_charging(
        self, pod: Pod, previous: Pod | None, after_command: bool
    ) -> None:
        request = self.api.async_get_smart_charging(pod=pod)
        # Which entities a pod gets depends on this, so without an earlier value a
        # failure must fail the poll, for setup to be retried
        if previous is None:
            smart_charging = await request
        else:
            fetched, smart_charging = await self.__async_optional(
                "smart charging status", pod, request
            )
            if not fetched:
                pod.smart_charging_status = previous.smart_charging_status
                pod.vehicle = previous.vehicle
                return

        status = smart_charging.status if smart_charging else None
        if smart_charging is not None and smart_charging.vehicles is not None:
            pod.vehicle = smart_charging.primary_vehicle
        elif previous is not None:
            pod.vehicle = previous.vehicle

        if status is not None:
            self._pod_home_ids.add(pod.id)
            self._not_pod_home.discard(pod.id)
            self._not_pod_home_replies.pop(pod.id, None)
        else:
            # One such reply can be a mistake, so wait for a second. Checks after commands
            # are only seconds apart, so the same mistake could be behind several of them
            replies = self._not_pod_home_replies.get(pod.id, 0)
            if not after_command:
                replies += 1
                self._not_pod_home_replies[pod.id] = replies
            if replies < 2:
                status = previous.smart_charging_status if previous else None
            elif pod.id not in self._pod_home_ids:
                self._not_pod_home.add(pod.id)

        pod.smart_charging_status = status
        if status is None and (
            smart_charging is None or smart_charging.vehicles is None
        ):
            pod.vehicle = None
