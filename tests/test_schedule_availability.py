"""Tests for Pod Point schedule and charging availability derivation."""

from datetime import datetime, timezone

from podpointclient.charge_override import ChargeOverride
from podpointclient.pod import Pod
from podpointclient.schedule import Schedule, ScheduleStatus

from custom_components.pod_point.schedule import compute_charging_availability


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
