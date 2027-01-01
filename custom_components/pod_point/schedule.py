"""Schedule and charging availability helpers for Pod Point."""

import contextlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from homeassistant.util import dt as dt_util
from podpointclient.factories import ScheduleFactory
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule, ScheduleStatus

from .const import SMART_CHARGING_ACTIVE

SOURCE_SMART_CHARGING = "smart_charging"

# A window this short is how charging is blocked, rather than a time to charge
BLOCKING_WINDOW = timedelta(seconds=1)

DAY_NAMES: dict[int, str] = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}

DAY_SHORT: dict[int, str] = {
    1: "Mon",
    2: "Tue",
    3: "Wed",
    4: "Thu",
    5: "Fri",
    6: "Sat",
    7: "Sun",
}


@dataclass(frozen=True)
class ChargingAvailability:
    """Derived charging availability and next/current window for a pod."""

    available: bool | None
    available_from: datetime | None
    available_to: datetime | None
    source: str
    reason: str
    schedules: list[dict[str, Any]]
    schedule_summary: str


def _parse_time(value: str | None) -> time | None:
    """Parse HH:MM or HH:MM:SS into a time object."""
    if not value:
        return None
    parts = value.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
        return time(hour=hour, minute=minute, second=second)
    except ValueError:
        return None


def _pod_tz(pod: Pod) -> tzinfo:
    """Return the time zone of the pod's schedules.

    Pods in the UK report "UTC", though their schedules keep to local time in summer. So
    that is no more than a default, and Home Assistant's own time zone is used instead.

    The coordinator has already loaded it, so this does not read it from disk.
    """
    if pod.timezone and pod.timezone != "UTC":
        try:
            zone = dt_util.get_time_zone(pod.timezone)
        # Before Home Assistant 2026.12, malformed names raise
        except (ValueError, OSError):
            zone = None
        if zone is not None:
            return zone
    return dt_util.get_default_time_zone()


async def async_load_time_zone(pod: Pod) -> None:
    """Load the pod's time zone without blocking, so that _pod_tz finds it cached."""
    if pod.timezone:
        with contextlib.suppress(ValueError, OSError):
            await dt_util.async_get_time_zone(pod.timezone)


def _active_schedules_for_pod(pod: Pod) -> list[Schedule]:
    """Choose Pod Home manual schedules when present, otherwise legacy charge schedules."""
    if pod.is_pod_home or pod.manual_schedules:
        return list(pod.manual_schedules)
    return list(pod.charge_schedules)


def _day(value: Any) -> int | None:
    """Return a day of the week from 1 (Monday) to 7, or None if it is not one."""
    try:
        day = int(value)
    except (TypeError, ValueError):
        return None
    return day if 1 <= day <= 7 else None


def _open_days(pod: Pod) -> set[int]:
    """The days on which charging is allowed at any time.

    Pod Point's app guide: "If a day has no charging schedule set or it has been
    deactivated, the vehicle will charge whenever it's plugged in on that day." The Pod
    Home guide does not say so, so its chargers are left to their active schedules.
    """
    if pod.is_pod_home or pod.manual_schedules:
        return set()
    days = [_day(sched.start_day) for sched in pod.charge_schedules]
    # With a day which cannot be read, there is no telling which are missing
    if not days or None in days:
        return set()
    closed = {
        day
        for day, sched in zip(days, pod.charge_schedules, strict=True)
        if sched.is_active is not False
    }
    return {day for day in DAY_NAMES if day not in closed}


def _day_name(value: Any) -> str:
    day = _day(value)
    return DAY_NAMES[day] if day is not None else str(value)


def _format_hhmm(value: str | None) -> str:
    if not value:
        return ""
    parts = value.split(":")
    return f"{parts[0]}:{parts[1]}" if len(parts) >= 2 else value


def _is_blocking(sched: Schedule) -> bool:
    """Is this a zero-length window or one which only exists to block charging?"""
    start, end = _parse_time(sched.start_time), _parse_time(sched.end_time)
    start_day = _day(sched.start_day)
    if start is None or end is None or start_day is None:
        return False
    days = ((_day(sched.end_day) or start_day) - start_day) % 7
    length = datetime.combine(date.min, end) - datetime.combine(date.min, start)
    length += timedelta(days=days)
    if length < timedelta(0):
        length += timedelta(days=1)
    return length <= BLOCKING_WINDOW


def is_schedule_blocked(schedules: Sequence[Schedule]) -> bool:
    """Return whether active schedules exist and only exist to block charging."""
    active = [sched for sched in schedules if sched.is_active is True]
    return bool(active) and all(_is_blocking(sched) for sched in active)


def blocking_schedules() -> list[Schedule]:
    """Return 7 daily 1-second blocking schedule entries."""
    return ScheduleFactory().build_schedules(enabled=True)


def serialize_schedules(schedules: Sequence[Schedule]) -> list[dict[str, Any]]:
    """Serialize schedules into JSON-compatible dicts without uids."""
    serialized: list[dict[str, Any]] = []
    for sched in schedules:
        start_day = _day(sched.start_day)
        if start_day is None:
            continue
        end_day = _day(sched.end_day) or start_day
        if (
            not isinstance(sched.start_time, str)
            or not sched.start_time
            or not isinstance(sched.end_time, str)
            or not sched.end_time
        ):
            continue
        serialized.append(
            {
                "start_day": start_day,
                "start_time": sched.start_time,
                "end_day": end_day,
                "end_time": sched.end_time,
                "is_active": bool(sched.is_active),
            }
        )
    return serialized


def deserialize_schedules(items: Sequence[Any]) -> list[Schedule]:
    """Reconstruct Schedule instances from serialized dicts, skipping malformed ones."""
    schedules: list[Schedule] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        start_day = _day(item.get("start_day"))
        end_day = _day(item.get("end_day"))
        start_time = item.get("start_time")
        end_time = item.get("end_time")
        if (
            start_day is None
            or end_day is None
            or not isinstance(start_time, str)
            or not start_time
            or not isinstance(end_time, str)
            or not end_time
        ):
            continue
        schedules.append(
            Schedule(
                start_day=start_day,
                start_time=start_time,
                end_day=end_day,
                end_time=end_time,
                status=ScheduleStatus(is_active=bool(item.get("is_active", False))),
            )
        )
    return schedules


def _summarize_schedules(
    schedules: list[Schedule], open_days: set[int]
) -> tuple[list[dict[str, Any]], str]:
    """Format schedules into attribute dicts and a concise summary string."""
    entries: list[dict[str, Any]] = []
    active_entries: list[Schedule] = []

    for sched in schedules:
        is_active = sched.is_active
        entries.append(
            {
                "day": _day_name(sched.start_day),
                "end_day": _day_name(sched.end_day),
                "start": sched.start_time,
                "end": sched.end_time,
                "active": is_active,
            }
        )
        if is_active:
            active_entries.append(sched)

    if not active_entries:
        known = all(sched.is_active is False for sched in schedules)
        return entries, "Off" if known else "Unknown"

    active_entries = [sched for sched in active_entries if not _is_blocking(sched)]
    if not active_entries:
        if not open_days:
            return entries, "Blocked"
        blocked = ", ".join(
            name for day, name in DAY_SHORT.items() if day not in open_days
        )
        return entries, f"Blocked {blocked}"

    time_pairs = {
        (_format_hhmm(s.start_time), _format_hhmm(s.end_time)) for s in active_entries
    }
    if len(time_pairs) == 1:
        start_str, end_str = next(iter(time_pairs))
        distinct_days = sorted(
            {day for s in active_entries if (day := _day(s.start_day)) is not None}
        )
        if len(distinct_days) == 7:
            return entries, f"Daily {start_str}–{end_str}"
        days = ", ".join(DAY_SHORT[day] for day in distinct_days) or "Unknown days"
        return entries, f"{days} {start_str}–{end_str}"

    return entries, f"{len(active_entries)} active windows"


def _to_utc_clamped(day: date, clock: time, tz: tzinfo) -> datetime:
    """Convert a local wall time to UTC, clamping spring-forward gaps to the transition."""
    dt = datetime.combine(day, clock, tzinfo=tz)
    utc = dt.astimezone(UTC)
    roundtrip = utc.astimezone(tz)
    if roundtrip.replace(tzinfo=None) == dt.replace(tzinfo=None):
        return utc

    # Nonexistent wall time during a spring-forward gap: find the transition instant
    target_offset = roundtrip.utcoffset()
    lo = int(dt.replace(fold=1).timestamp())
    hi = int(utc.timestamp())
    while lo < hi:
        mid = (lo + hi) // 2
        if (
            datetime.fromtimestamp(mid, tz=UTC).astimezone(tz).utcoffset()
            == target_offset
        ):
            hi = mid
        else:
            lo = mid + 1
    return datetime.fromtimestamp(hi, tz=UTC)


def _expand_windows(
    schedules: list[Schedule],
    now_local: datetime,
    tz: tzinfo,
    open_days: set[int],
) -> list[tuple[datetime, datetime]]:
    """Expand active weekly schedules into (start, end) windows around now, in UTC.

    Times in the same time zone are compared by their clock time, which goes wrong when
    the clocks change, so the windows are converted before anything compares them.
    """
    monday = now_local.date() - timedelta(days=now_local.isoweekday() - 1)
    windows: list[tuple[datetime, datetime]] = []

    for week_offset in (-1, 0, 1):
        for day in open_days:
            date_ = monday + timedelta(weeks=week_offset, days=day - 1)
            windows.append(
                (
                    _to_utc_clamped(date_, time.min, tz),
                    _to_utc_clamped(date_ + timedelta(days=1), time.min, tz),
                )
            )

        for sched in schedules:
            start_day = _day(sched.start_day)
            start_t = _parse_time(sched.start_time)
            end_t = _parse_time(sched.end_time)
            if (
                not sched.is_active
                or start_day is None
                or start_t is None
                or end_t is None
            ):
                continue

            end_day = _day(sched.end_day) or start_day
            start_date = monday + timedelta(weeks=week_offset, days=start_day - 1)
            end_date = start_date + timedelta(days=(end_day - start_day) % 7)
            if end_date == start_date and end_t < start_t:
                end_date += timedelta(days=1)

            start_utc = _to_utc_clamped(start_date, start_t, tz)
            end_utc = _to_utc_clamped(end_date, end_t, tz)
            # Only there to block charging, or skipped by the clocks going forward. Left
            # out before windows are joined, so that it does not make another one longer
            if end_utc - start_utc <= BLOCKING_WINDOW:
                continue

            windows.append((start_utc, end_utc))

    # Join windows which overlap or follow on, as charging does not stop between them
    merged: list[tuple[datetime, datetime]] = []
    for start_utc, end_utc in sorted(windows):
        if merged and start_utc <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end_utc))
        else:
            merged.append((start_utc, end_utc))
    return merged


def compute_charging_availability(
    pod: Pod,
    now: datetime | None = None,
) -> ChargingAvailability:
    """Compute whether charging is available now and the current/next window."""
    tz = _pod_tz(pod)
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    now_local = now_utc.astimezone(tz)

    raw_schedules = _active_schedules_for_pod(pod)
    open_days = _open_days(pod)
    schedule_entries, schedule_summary = _summarize_schedules(raw_schedules, open_days)

    override = pod.charge_override
    # 1. Timed Boost / Charge Override active
    if (
        override is not None
        and override.ends_at is not None
        and override.ends_at > now_utc
    ):
        # In the zone the user sees every other time in
        end_label = dt_util.as_local(override.ends_at).strftime("%H:%M")
        return ChargingAvailability(
            available=True,
            available_from=override.requested_at,
            available_to=override.ends_at,
            source="boost",
            reason=f"Boost active until {end_label}",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 2. Pod Home Smart Charging active — cloud manages windows dynamically. An
    # open-ended override left over from Basic mode no longer applies
    if pod.smart_charging_status == SMART_CHARGING_ACTIVE:
        charging_state = (pod.charging_state or "").lower()
        if charging_state == "charging":
            available: bool | None = True
            reason = "Smart charging is currently delivering power"
        elif charging_state == "suspended-evse":
            available = False
            reason = "Smart charging has paused charging"
        else:
            available = None
            reason = "Managed dynamically by Pod Point Smart charging"
        return ChargingAvailability(
            available=available,
            available_from=None,
            available_to=None,
            source=SOURCE_SMART_CHARGING,
            reason=reason,
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 3. Open-ended Override / Always On
    if (
        override is not None
        and override.ends_at is None
        and override.requested_at is not None
    ):
        return ChargingAvailability(
            available=True,
            available_from=override.requested_at,
            available_to=None,
            source="always_on",
            reason=(
                "Basic charging mode is set to Always on"
                if pod.is_pod_home
                else "Manual charge mode is on"
            ),
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 4. Schedule-driven (Basic / Legacy)
    if all(sched.is_active is False for sched in raw_schedules):
        return ChargingAvailability(
            available=True,
            available_from=None,
            available_to=None,
            source="unscheduled",
            reason="No active charging schedule",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    windows = _expand_windows(raw_schedules, now_local, tz, open_days)
    # Joined up all week, so any end would only be that of the weeks we looked at. A
    # window of a week can also have a gap either side of it when the clocks go back
    if len(windows) == 1 and windows[0][1] - windows[0][0] >= timedelta(days=7):
        return ChargingAvailability(
            available=True,
            available_from=None,
            available_to=None,
            source="schedule",
            reason="Charging is scheduled at all times",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    for start, end in windows:
        if start <= now_utc < end:
            start_local, end_local = start.astimezone(tz), end.astimezone(tz)
            days = ("", "")
            nights = (end_local.date() - start_local.date()).days
            if nights > 1 or (nights == 1 and end_local.time() >= start_local.time()):
                days = (
                    f"{DAY_SHORT[start_local.isoweekday()]} ",
                    f"{DAY_SHORT[end_local.isoweekday()]} ",
                )
            reason = (
                f"Inside active schedule window "
                f"({days[0]}{start_local:%H:%M}–{days[1]}{end_local:%H:%M})"
                if now_local.isoweekday() not in open_days
                else "No schedule is active today, so charging is allowed at any time"
            )
        elif start > now_utc:
            start_local = start.astimezone(tz)
            reason = (
                f"Outside schedule; next window starts "
                f"{DAY_SHORT[start_local.isoweekday()]} {start_local:%H:%M}"
            )
        else:
            continue

        return ChargingAvailability(
            available=start <= now_utc,
            available_from=start,
            available_to=end,
            source="schedule",
            reason=reason,
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    return ChargingAvailability(
        available=False,
        available_from=None,
        available_to=None,
        source="schedule",
        reason=(
            "Charging is blocked by the schedule"
            if schedule_summary.startswith("Blocked")
            else "Outside active charging schedule"
        ),
        schedules=schedule_entries,
        schedule_summary=schedule_summary,
    )


def next_availability_change(pod: Pod, now: datetime) -> datetime | None:
    """When charging next becomes available or unavailable, if that is known.

    Also at midnight between a day with a schedule and one without, as the reason
    says which today is.
    """
    info = compute_charging_availability(pod, now)
    moments = [info.available_from, info.available_to]
    if info.source == "schedule" and info.available and info.available_to is not None:
        tz, open_days = _pod_tz(pod), _open_days(pod)
        today = now.astimezone(tz).date()
        tomorrow = today + timedelta(days=1)
        if (today.isoweekday() in open_days) != (tomorrow.isoweekday() in open_days):
            moments.append(_to_utc_clamped(tomorrow, time.min, tz))
    return min(
        (moment for moment in moments if moment is not None and moment > now),
        default=None,
    )
