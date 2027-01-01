"""Tests for Pod Point schedule and charging availability derivation."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from homeassistant.util import dt as dt_util
from podpointclient.charge_override import ChargeOverride
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule, ScheduleStatus
import pytest

from custom_components.pod_point.schedule import (
    blocking_schedules,
    compute_charging_availability,
    deserialize_schedules,
    is_schedule_blocked,
    next_availability_change,
    serialize_schedules,
)


@pytest.fixture(autouse=True)
def utc_home_assistant():
    """Pods which report UTC use Home Assistant's time zone"""
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", timezone.utc):
        yield


def _make_daily_schedules(
    start: str, end: str, *, active: bool = True
) -> list[Schedule]:
    return [
        Schedule(
            uid=f"s-{day}",
            start_day=day,
            start_time=start,
            end_day=day,
            end_time=end,
            status=ScheduleStatus(is_active=active),
        )
        for day in range(1, 8)
    ]


def test_inside_active_schedule_window():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00")

    # Wednesday 2026-12-23 01:00 UTC -> inside window
    now = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is True
    assert info.source == "schedule"
    assert info.reason == "Inside active schedule window (00:30–04:30)"
    assert info.schedule_summary == "Daily 00:30–04:30"
    assert info.available_from == datetime(2026, 12, 23, 0, 30, tzinfo=timezone.utc)
    assert info.available_to == datetime(2026, 12, 23, 4, 30, tzinfo=timezone.utc)


def test_before_next_schedule_window():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00")

    # Wednesday 2026-12-23 18:00 UTC -> next window is Thursday 00:30–04:30
    now = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is False
    assert info.source == "schedule"
    assert info.reason == "Outside schedule; next window starts Thu 00:30"
    assert info.available_from == datetime(2026, 12, 24, 0, 30, tzinfo=timezone.utc)
    assert info.available_to == datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)


def test_overnight_schedule_window():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = [
        Schedule(
            uid="mon-overnight",
            start_day=1,
            start_time="23:30:00",
            end_day=2,
            end_time="05:30:00",
            status=ScheduleStatus(is_active=True),
        )
    ]

    # Tuesday 2026-12-22 02:00 UTC -> inside Monday's overnight window
    now = datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is True
    assert info.available_from == datetime(2026, 12, 21, 23, 30, tzinfo=timezone.utc)
    assert info.available_to == datetime(2026, 12, 22, 5, 30, tzinfo=timezone.utc)


def test_always_on_override_takes_precedence():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00")
    pod.charge_override = ChargeOverride(
        data={
            "ppid": "PSL-1",
            "requested_at": "2026-12-23T12:00:00+00:00",
            "received_at": "2026-12-23T12:00:01+00:00",
            "ends_at": None,
        }
    )

    now = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is True
    assert info.source == "always_on"
    assert info.reason == "Basic charging mode is set to Always on"
    assert info.available_from == datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    assert info.available_to is None


def test_boost_override_takes_precedence():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00")
    pod.charge_override = ChargeOverride(
        data={
            "ppid": "PSL-1",
            "requested_at": "2026-12-23T17:30:00+00:00",
            "received_at": "2026-12-23T17:30:01+00:00",
            "ends_at": "2099-12-23T19:30:00+00:00",
        }
    )

    now = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is True
    assert info.source == "boost"
    assert info.available_to == datetime(2099, 12, 23, 19, 30, tzinfo=timezone.utc)


def test_smart_charging_active_uses_charging_state():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "ACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00")

    pod.charging_state = "suspended-evse"
    info_paused = compute_charging_availability(pod)
    assert info_paused.available is False
    assert info_paused.source == "smart_charging"
    assert info_paused.available_from is None
    assert info_paused.available_to is None

    pod.charging_state = "charging"
    info_charging = compute_charging_availability(pod)
    assert info_charging.available is True


def test_no_active_schedules_is_unscheduled_available():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = _make_daily_schedules("00:30:00", "04:30:00", active=False)

    info = compute_charging_availability(pod)
    assert info.available is True
    assert info.source == "unscheduled"
    assert info.schedule_summary == "Off"
    assert info.available_from is None
    assert info.available_to is None


def _pod_with(*windows, tz="Europe/London"):
    """A pod with (start_day, start_time, end_day, end_time) windows."""
    pod = Pod(data={"ppid": "PSL-1", "timezone": tz})
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules = [
        Schedule(
            uid=None,
            start_day=start_day,
            start_time=start_time,
            end_day=end_day,
            end_time=end_time,
            status=ScheduleStatus(is_active=True),
        )
        for start_day, start_time, end_day, end_time in windows
    ]
    return pod


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_window_while_the_clocks_go_back():
    # 01:00-02:00 happens twice on 2026-10-25. 01:30 means the first time
    pod = _pod_with((7, "01:30", 7, "04:30"))
    info = compute_charging_availability(pod, now=_utc(2026, 10, 25, 1, 15))
    assert info.available is True
    assert info.available_from == _utc(2026, 10, 25, 0, 30)
    assert info.available_to == _utc(2026, 10, 25, 4, 30)

    pod = _pod_with((7, "00:30", 7, "01:30"))
    info = compute_charging_availability(pod, now=_utc(2026, 10, 25, 1, 15))
    assert info.available is False
    assert info.available_from == _utc(2026, 11, 1, 0, 30)


def test_window_while_the_clocks_go_forward():
    # 01:00-02:00 does not happen on 2026-03-29: 01:30 clamps to 02:00 BST (01:00 UTC)
    pod = _pod_with((7, "01:30", 7, "02:30"))
    info = compute_charging_availability(pod, now=_utc(2026, 3, 28, 12, 0))
    assert info.available is False
    assert info.available_from == _utc(2026, 3, 29, 1, 0)
    assert info.available_to == _utc(2026, 3, 29, 1, 30)

    pod = _pod_with((7, "01:30", 7, "02:15"))
    info = compute_charging_availability(pod, now=_utc(2026, 3, 28, 12, 0))
    assert info.available is False
    assert info.available_from == _utc(2026, 3, 29, 1, 0)
    assert info.available_to == _utc(2026, 3, 29, 1, 15)

    # Entirely inside the skipped hour is still skipped
    pod = _pod_with((7, "01:30", 7, "01:45"))
    info = compute_charging_availability(pod, now=_utc(2026, 3, 28, 12, 0))
    assert info.available is False
    assert info.available_from == _utc(2026, 4, 5, 0, 30)
    assert info.available_to == _utc(2026, 4, 5, 0, 45)


def test_times_are_in_the_pods_time_zone():
    pod = _pod_with((3, "00:30", 3, "04:30"), tz="America/New_York")
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 6, 0))
    assert info.available_from == _utc(2026, 12, 23, 5, 30)
    assert info.reason == "Inside active schedule window (00:30–04:30)"


def test_unknown_time_zone_is_home_assistants():
    for tz in ("Not/AZone", "../bad", None):
        pod = _pod_with((3, "00:30", 3, "04:30"), tz=tz)
        info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 1, 0))
        assert info.available_from == _utc(2026, 12, 23, 0, 30)


def test_adjacent_and_overlapping_windows_are_joined():
    pod = _pod_with(
        (3, "00:30", 3, "02:00"), (3, "02:00", 3, "04:00"), (3, "03:00", 3, "05:00")
    )
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 1, 0))
    assert info.available_from == _utc(2026, 12, 23, 0, 30)
    assert info.available_to == _utc(2026, 12, 23, 5, 0)


def test_scheduled_all_week_has_no_end():
    pod = _pod_with(*[(day, "00:00", day % 7 + 1, "00:00") for day in range(1, 8)])
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 1, 0))
    assert info.available is True
    assert info.available_from is None
    assert info.available_to is None


def test_unexpected_days():
    pod = _pod_with(("3", "00:30", "3", "04:30"), ("MONDAY", "00:30", None, "04:30"))
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 1, 0))
    assert info.available is True
    assert info.schedule_summary == "Wed 00:30–04:30"
    assert [entry["day"] for entry in info.schedules] == ["Wednesday", "MONDAY"]


def test_summary_only_says_daily_for_every_day():
    pod = _pod_with(*[(1, "00:30", 1, "04:30")] * 7)
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 1, 0))
    assert info.schedule_summary == "Mon 00:30–04:30"


def test_boost_expires_relative_to_now():
    pod = _pod_with((3, "00:30", 3, "04:30"))
    pod.charge_override = ChargeOverride(
        data={
            "requested_at": "2026-12-23T10:00:00+00:00",
            "ends_at": "2026-12-23T11:00:00+00:00",
        }
    )
    during = compute_charging_availability(pod, now=_utc(2026, 12, 23, 10, 59))
    after = compute_charging_availability(pod, now=_utc(2026, 12, 23, 11, 0))
    assert (during.source, during.available) == ("boost", True)
    assert (after.source, after.available) == ("schedule", False)


def test_smart_charging_ignores_a_leftover_always_on_override():
    pod = _pod_with((3, "00:30", 3, "04:30"))
    pod.smart_charging_status = "ACTIVE"
    pod.charge_override = ChargeOverride(
        data={"requested_at": "2026-12-23T10:00:00+00:00"}
    )
    info = compute_charging_availability(pod, now=_utc(2026, 12, 23, 12, 0))
    assert info.source == "smart_charging"


def test_window_which_blocks_charging_never_opens():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.charge_schedules = _make_daily_schedules("00:00:00", "00:00:01")

    now = datetime(2026, 12, 23, 0, 0, 0, 500000, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available is False
    # A time to start charging would set off automations every night
    assert info.available_from is None
    assert info.available_to is None
    assert info.schedule_summary == "Blocked"
    assert info.reason == "Charging is blocked by the schedule"


def test_manual_mode_does_not_mention_a_pod_home_control():
    pod = Pod(data={"ppid": "PSL-1", "timezone": "UTC"})
    pod.charge_override = ChargeOverride(
        data={"ppid": "PSL-1", "requested_at": "2026-12-23T12:00:00+00:00"}
    )

    info = compute_charging_availability(pod)

    assert info.source == "always_on"
    assert info.reason == "Manual charge mode is on"


def _legacy(active_days, all_days=range(1, 8), start="01:00:00", end="05:00:00"):
    pod = Pod(data={"ppid": "PSL-1", "timezone": "Europe/London"})
    pod.charge_schedules = [
        Schedule(
            uid=f"s-{day}",
            start_day=day,
            start_time=start,
            end_day=day,
            end_time=end,
            status=ScheduleStatus(is_active=day in active_days),
        )
        for day in all_days
    ]
    return pod


@pytest.mark.parametrize("all_days", [range(1, 8), range(1, 6)])
def test_day_without_an_active_schedule_is_open(all_days):
    """Pod Point's app guide says the car charges whenever it is plugged in that day"""
    pod = _legacy(range(1, 6), all_days)

    def at(day, hour, minute=0):
        now = datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)
        return compute_charging_availability(pod, now=now)

    # Friday, after its window: the next one is the whole weekend
    friday = at(18, 12)
    assert friday.available is False
    assert friday.available_from == datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert friday.available_to == datetime(2026, 12, 21, tzinfo=timezone.utc)

    for day in (19, 20):
        weekend = at(day, 12)
        assert weekend.available is True
        assert weekend.reason.startswith("No schedule is active today")
        assert weekend.available_to == datetime(2026, 12, 21, tzinfo=timezone.utc)

    # Monday, before and in its window
    assert at(21, 0, 30).available is False
    assert at(21, 2).available is True


def test_open_day_follows_the_pods_clock():
    """25 hours, on the day the clocks go back"""
    pod = _legacy(range(1, 7))
    now = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)
    info = compute_charging_availability(pod, now=now)

    assert info.available_from == datetime(2026, 10, 24, 23, tzinfo=timezone.utc)
    assert info.available_to == datetime(2026, 10, 26, 0, tzinfo=timezone.utc)


def test_blocked_every_day_has_no_open_day():
    pod = _legacy(range(1, 8), start="00:00:00", end="00:00:01")
    now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)

    assert compute_charging_availability(pod, now=now).available is False


def test_pod_home_day_which_is_off_is_not_open():
    """Its guide says to activate every day the schedule should apply to"""
    pod = _legacy(range(1, 6))
    pod.manual_schedules, pod.charge_schedules = pod.charge_schedules, []
    pod.smart_charging_status = "INACTIVE"
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)

    assert compute_charging_availability(pod, now=now).available is False


def test_blocking_window_does_not_lengthen_an_open_day():
    pod = _legacy(range(1, 7), start="00:00:00", end="00:00:01")
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)

    info = compute_charging_availability(pod, now=now)
    assert info.available_to == datetime(2026, 12, 21, tzinfo=timezone.utc)
    now = datetime(2026, 12, 21, tzinfo=timezone.utc)
    assert compute_charging_availability(pod, now=now).available is False


def test_reason_names_the_days_of_a_window_which_began_on_an_open_day():
    pod = _legacy(range(1, 7), start="00:00:00")
    now = datetime(2026, 12, 21, 1, tzinfo=timezone.utc)

    info = compute_charging_availability(pod, now=now)
    assert info.reason == "Inside active schedule window (Sun 00:00–Mon 05:00)"


def test_summary_names_the_blocked_days():
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)

    def summary(days):
        pod = _legacy(days, start="00:00:00", end="00:00:01")
        info = compute_charging_availability(pod, now=now)
        return info.available, info.schedule_summary

    assert summary(range(1, 6)) == (True, "Blocked Mon, Tue, Wed, Thu, Fri")
    assert summary(range(1, 8)) == (False, "Blocked")


@pytest.mark.parametrize("day", [21, 28])
def test_weekly_gap_around_the_clocks_going_back(day):
    """That week is an hour longer, so is over seven days even with the gap"""
    pod = _legacy([3], start="00:00:00", end="23:30:00")
    # 23:45 in London, on the Wednesday before (BST) or after (GMT)
    now = datetime(2026, 10, day, 22 if day == 21 else 23, 45, tzinfo=timezone.utc)

    info = compute_charging_availability(pod, now=now)
    assert info.available is False
    assert info.available_from == now + timedelta(minutes=15)


def test_reason_is_updated_at_midnight_after_an_open_day():
    pod = _legacy([1, 3, 4, 5, 6, 7], start="00:00:00", end="06:00:00")
    tuesday = datetime(2026, 12, 22, 23, 59, tzinfo=timezone.utc)

    midnight = next_availability_change(pod, tuesday)
    assert midnight == datetime(2026, 12, 23, tzinfo=timezone.utc)
    before = compute_charging_availability(pod, now=tuesday)
    after = compute_charging_availability(pod, now=midnight)
    assert before.available is after.available is True
    assert before.reason.startswith("No schedule is active today")
    assert after.reason == "Inside active schedule window (Tue 00:00–Wed 06:00)"


def _window(day, start, end_day, end, active=True):
    return Schedule(
        uid=f"{day}-{start}",
        start_day=day,
        start_time=start,
        end_day=end_day,
        end_time=end,
        status=ScheduleStatus(is_active=active),
    )


def _pod(*windows, timezone_name="UTC"):
    pod = Pod(data={"ppid": "PSL-1", "timezone": timezone_name})
    pod.charge_schedules = list(windows)
    return pod


def test_blocking_window_before_another_does_not_lengthen_it():
    off = [_window(day, "01:00:00", day, "02:00:00", False) for day in range(2, 8)]
    pod = _pod(_window(1, "23:59:59", 2, "00:00:00"), *off)
    now = datetime(2026, 12, 21, 23, 59, 59, tzinfo=timezone.utc)

    info = compute_charging_availability(pod, now=now)
    assert info.available is False
    assert info.available_from == now + timedelta(seconds=1)
    assert info.schedule_summary == "Blocked Mon"


def test_summary_leaves_out_blocking_windows():
    blocked = [_window(str(day), "00:00:00", day, "00:00:01") for day in range(1, 6)]
    now = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)

    def summary(*windows):
        pod = _pod(*windows)
        return compute_charging_availability(pod, now=now).schedule_summary

    assert summary(*blocked) == "Blocked Mon, Tue, Wed, Thu, Fri"
    assert summary(*blocked, _window(6, "01:00:00", 6, "05:00:00")) == "Sat 01:00–05:00"
    unknown = _window(1, "01:00:00", 1, "05:00:00", None)
    assert summary(unknown) == "Unknown"


def test_zero_length_schedule_skipped_consistently():
    """Zero-length schedules (00:00:00–00:00:00) are skipped in summary and windows."""
    zero = [_window(day, "00:00:00", day, "00:00:00") for day in range(1, 8)]
    pod = _pod(*zero)
    pod.smart_charging_status = "INACTIVE"
    pod.manual_schedules, pod.charge_schedules = pod.charge_schedules, []

    info = compute_charging_availability(
        pod, now=datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
    )
    assert info.available is False
    assert info.available_from is None
    assert info.available_to is None
    assert info.schedule_summary == "Blocked"


@pytest.mark.parametrize(
    "window,now,expected",
    [
        # A day of 25 hours, a night an hour short, and exactly a day
        ((7, "00:00:00", 7, "23:30:00"), (10, 25), "(00:00–23:30)"),
        ((6, "23:00:00", 7, "23:30:00"), (3, 29), "(Sat 23:00–Sun 23:30)"),
        ((6, "23:00:00", 7, "23:00:00"), (12, 20), "(Sat 23:00–Sun 23:00)"),
        ((6, "23:00:00", 7, "13:00:00"), (12, 20), "(23:00–13:00)"),
    ],
)
def test_reason_names_the_days_only_when_needed(window, now, expected):
    others = [_window(day, "01:00:00", day, "02:00:00") for day in range(1, 8)]
    pod = _pod(_window(*window), *others, timezone_name="Europe/London")
    now = datetime(2026, *now, 12, tzinfo=timezone.utc)

    info = compute_charging_availability(pod, now=now)
    assert info.reason == f"Inside active schedule window {expected}"


def test_no_update_at_midnight_between_open_days():
    pod = _legacy([1])
    now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
    sunday = datetime(2026, 12, 27, tzinfo=timezone.utc)

    assert next_availability_change(pod, now) == sunday + timedelta(days=1)


@pytest.mark.parametrize("name", ["UTC", None, "Not/AZone"])
def test_pod_without_a_time_zone_of_its_own_uses_home_assistants(name):
    """Pods in the UK report UTC, but their schedules do not shift in summer"""
    pod = _pod(_window(3, "00:30:00", 3, "04:30:00"), timezone_name=name)
    others = [_window(day, "00:30:00", day, "04:30:00") for day in (1, 2, 4, 5, 6, 7)]
    pod.charge_schedules += others
    now = datetime(2026, 7, 1, 0, tzinfo=timezone.utc)
    london = dt_util.get_time_zone("Europe/London")

    with patch.object(dt_util, "DEFAULT_TIME_ZONE", london):
        info = compute_charging_availability(pod, now=now)
        assert info.available is True
        assert info.available_from == datetime(2026, 6, 30, 23, 30, tzinfo=timezone.utc)
        assert info.reason == "Inside active schedule window (00:30–04:30)"

        pod.charge_override = ChargeOverride(
            data={
                "requested_at": "2026-07-01T12:00:00Z",
                "ends_at": "2026-07-01T13:00:00Z",
            }
        )
        now = datetime(2026, 7, 1, 12, 30, tzinfo=timezone.utc)
        info = compute_charging_availability(pod, now=now)
        assert info.reason == "Boost active until 14:00"


def test_is_schedule_blocked():
    assert is_schedule_blocked(_make_daily_schedules("00:00:00", "00:00:01")) is True
    assert (
        is_schedule_blocked(_make_daily_schedules("00:00:00", "00:00:00", active=False))
        is False
    )
    assert is_schedule_blocked(_make_daily_schedules("00:30:00", "04:30:00")) is False
    assert (
        is_schedule_blocked(
            [
                *_make_daily_schedules("00:00:00", "00:00:01")[:6],
                _window(7, "00:30:00", 7, "04:30:00"),
            ]
        )
        is False
    )
    assert is_schedule_blocked([]) is False


def test_blocking_schedules():
    schedules = blocking_schedules()

    assert len(schedules) == 7
    assert [(s.start_day, s.end_day) for s in schedules] == [
        (day, day) for day in range(1, 8)
    ]
    assert all(
        s.start_time == "00:00:00" and s.end_time == "00:00:01" and s.is_active is True
        for s in schedules
    )
    assert is_schedule_blocked(schedules) is True


def test_serialize_and_deserialize_schedules():
    original = [
        Schedule(
            uid="secret-1",
            start_day=1,
            start_time="23:30:00",
            end_day=2,
            end_time="05:30:00",
            status=ScheduleStatus(is_active=True),
        ),
        Schedule(
            uid="secret-2",
            start_day=2,
            start_time="00:00:00",
            end_day=2,
            end_time="00:00:00",
            status=ScheduleStatus(is_active=False),
        ),
    ]

    serialized = serialize_schedules(original)
    assert serialized == [
        {
            "start_day": 1,
            "start_time": "23:30:00",
            "end_day": 2,
            "end_time": "05:30:00",
            "is_active": True,
        },
        {
            "start_day": 2,
            "start_time": "00:00:00",
            "end_day": 2,
            "end_time": "00:00:00",
            "is_active": False,
        },
    ]
    assert all("uid" not in item for item in serialized)

    malformed = [
        "not-a-dict",
        {
            "start_day": None,
            "end_day": 1,
            "start_time": "00:00:00",
            "end_time": "01:00:00",
        },
        {
            "start_day": 1,
            "end_day": 8,
            "start_time": "00:00:00",
            "end_time": "01:00:00",
        },
        {"start_day": 1, "end_day": 1, "start_time": "", "end_time": "01:00:00"},
        {"start_day": 1, "end_day": 1, "start_time": "00:00:00", "end_time": 123},
    ]
    round_tripped = deserialize_schedules([*serialized, *malformed])

    assert len(round_tripped) == 2
    assert all(s.uid is None for s in round_tripped)
    assert [
        (s.start_day, s.start_time, s.end_day, s.end_time, s.is_active)
        for s in round_tripped
    ] == [
        (1, "23:30:00", 2, "05:30:00", True),
        (2, "00:00:00", 2, "00:00:00", False),
    ]
