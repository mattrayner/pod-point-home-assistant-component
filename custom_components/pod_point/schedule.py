"""Schedule and charging availability helpers for Pod Point."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from podpointclient.pod import Pod
from podpointclient.schedule import Schedule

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


def _pod_tz(pod: Pod) -> ZoneInfo | timezone:
    """Return the pod's configured timezone, falling back to UTC."""
    tz_name = getattr(pod, "timezone", None)
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            pass
    return timezone.utc


def _active_schedules_for_pod(pod: Pod) -> list[Schedule]:
    """Choose Pod Home manual schedules when present, otherwise legacy charge schedules."""
    manual = getattr(pod, "manual_schedules", None) or []
    if getattr(pod, "smart_charging_status", None) is not None or manual:
        return list(manual)
    return list(getattr(pod, "charge_schedules", None) or [])


def _format_hhmm(value: str | None) -> str:
    if not value:
        return ""
    parts = value.split(":")
    return f"{parts[0]}:{parts[1]}" if len(parts) >= 2 else value


def _summarize_schedules(schedules: list[Schedule]) -> tuple[list[dict[str, Any]], str]:
    """Format schedules into attribute dicts and a concise summary string."""
    entries: list[dict[str, Any]] = []
    active_entries: list[Schedule] = []

    for sched in schedules:
        is_active = bool(sched.is_active)
        entries.append(
            {
                "day": DAY_NAMES.get(sched.start_day or 0, str(sched.start_day)),
                "end_day": DAY_NAMES.get(sched.end_day or 0, str(sched.end_day)),
                "start": sched.start_time,
                "end": sched.end_time,
                "active": is_active,
            }
        )
        if is_active:
            active_entries.append(sched)

    if not active_entries:
        return entries, "Off"

    time_pairs = {
        (_format_hhmm(s.start_time), _format_hhmm(s.end_time)) for s in active_entries
    }
    if len(time_pairs) == 1:
        start_str, end_str = next(iter(time_pairs))
        if len(active_entries) == 7:
            return entries, f"Daily {start_str}–{end_str}"
        days = ", ".join(
            DAY_SHORT.get(s.start_day or 0, str(s.start_day))
            for s in sorted(active_entries, key=lambda s: s.start_day or 0)
        )
        return entries, f"{days} {start_str}–{end_str}"

    return entries, f"{len(active_entries)} active windows"


def _expand_windows(
    schedules: list[Schedule],
    now_local: datetime,
    tz: ZoneInfo | timezone,
) -> list[tuple[datetime, datetime]]:
    """Expand active weekly schedules into concrete (start, end) windows around now."""
    # Start of the current ISO week (Monday 00:00 in pod tz)
    monday = (now_local - timedelta(days=now_local.isoweekday() - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    windows: list[tuple[datetime, datetime]] = []

    for week_offset in (-1, 0, 1):
        week_base = monday + timedelta(weeks=week_offset)
        for sched in schedules:
            if not sched.is_active:
                continue
            if not sched.start_day or not (1 <= sched.start_day <= 7):
                continue
            start_t = _parse_time(sched.start_time)
            end_t = _parse_time(sched.end_time)
            if start_t is None or end_t is None:
                continue

            start_date = (week_base + timedelta(days=sched.start_day - 1)).date()
            start_dt = datetime.combine(start_date, start_t, tzinfo=tz)

            end_day = (
                sched.end_day
                if sched.end_day and 1 <= sched.end_day <= 7
                else sched.start_day
            )
            day_diff = (end_day - sched.start_day) % 7
            end_date = start_date + timedelta(days=day_diff)
            end_dt = datetime.combine(end_date, end_t, tzinfo=tz)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)

            windows.append((start_dt, end_dt))

    windows.sort(key=lambda pair: pair[0])
    return windows


def compute_charging_availability(
    pod: Pod,
    now: datetime | None = None,
) -> ChargingAvailability:
    """Compute whether charging is available now and the current/next window."""
    tz = _pod_tz(pod)
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_local = now_utc.astimezone(tz)

    raw_schedules = _active_schedules_for_pod(pod)
    schedule_entries, schedule_summary = _summarize_schedules(raw_schedules)

    override = pod.charge_override
    # 1. Timed Boost / Charge Override active
    if override is not None and override.active:
        end_label = (
            override.ends_at.astimezone(tz).strftime("%H:%M")
            if override.ends_at is not None
            else None
        )
        return ChargingAvailability(
            available=True,
            available_from=override.requested_at,
            available_to=override.ends_at,
            source="boost",
            reason=f"Boost active until {end_label}" if end_label else "Boost active",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 2. Open-ended Override / Always On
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
            reason="Basic charging mode is set to Always on",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 3. Pod Home Smart Charging active — cloud manages windows dynamically
    if getattr(pod, "smart_charging_status", None) == "ACTIVE":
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
            source="smart_charging",
            reason=reason,
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    # 4. Schedule-driven (Basic / Legacy)
    windows = _expand_windows(raw_schedules, now_local, tz)
    if not windows:
        return ChargingAvailability(
            available=True,
            available_from=None,
            available_to=None,
            source="unscheduled",
            reason="No active charging schedule",
            schedules=schedule_entries,
            schedule_summary=schedule_summary,
        )

    for start_dt, end_dt in windows:
        if start_dt <= now_local < end_dt:
            return ChargingAvailability(
                available=True,
                available_from=start_dt.astimezone(timezone.utc),
                available_to=end_dt.astimezone(timezone.utc),
                source="schedule",
                reason=(
                    f"Inside active schedule window "
                    f"({start_dt.strftime('%H:%M')}–{end_dt.strftime('%H:%M')})"
                ),
                schedules=schedule_entries,
                schedule_summary=schedule_summary,
            )

    for start_dt, end_dt in windows:
        if start_dt > now_local:
            day_label = DAY_SHORT.get(start_dt.isoweekday(), "")
            return ChargingAvailability(
                available=False,
                available_from=start_dt.astimezone(timezone.utc),
                available_to=end_dt.astimezone(timezone.utc),
                source="schedule",
                reason=(
                    f"Outside schedule; next window starts "
                    f"{day_label} {start_dt.strftime('%H:%M')}"
                ).strip(),
                schedules=schedule_entries,
                schedule_summary=schedule_summary,
            )

    return ChargingAvailability(
        available=False,
        available_from=None,
        available_to=None,
        source="schedule",
        reason="Outside active charging schedule",
        schedules=schedule_entries,
        schedule_summary=schedule_summary,
    )
