"""The whole integration, with the real client, against replies recorded from a real
Pod Home charger. Nothing between Home Assistant and the HTTP requests is mocked."""

import json
from unittest.mock import patch

import aiohttp
from homeassistant.helpers import entity_registry as er
from podpointclient.smart_charging import SmartCharging
import pytest

from custom_components.pod_point.const import DOMAIN
from custom_components.pod_point.diagnostics import async_get_config_entry_diagnostics

from .recorded import RecordedPodPoint
from .test_quality import set_up

SMART = "switch.psl_123456_smart_charging"
MODE = "select.psl_123456_basic_charging_mode"


class Response:
    """The parts of an aiohttp response which the client uses"""

    def __init__(self, answer):
        body = answer["body"]
        self.status = answer["status"]
        self.content_type = answer["content_type"] or "application/octet-stream"
        self.headers = {"Content-Type": self.content_type}
        self._body = "" if body is None else json.dumps(body)

    async def read(self):
        return self._body.encode()

    async def text(self, *args, **kwargs):
        return self._body

    async def json(self, *args, **kwargs):
        if self.content_type != "application/json":
            raise aiohttp.ContentTypeError(None, (), message=self.content_type)
        return json.loads(self._body)

    def release(self):
        pass


@pytest.fixture(name="pod_point")
def pod_point_fixture():
    recorded = RecordedPodPoint()

    async def request(_, method, url, **kwargs):
        path = str(url).split("?", maxsplit=1)[0]
        return Response(recorded.handle(method.upper(), path, kwargs.get("json")))

    with patch("aiohttp.ClientSession._request", new=request):
        yield recorded


def state(hass, entity_id):
    found = hass.states.get(entity_id)
    return found and found.state


async def call(hass, domain, service, **data):
    await hass.services.async_call(domain, service, data, blocking=True)
    await hass.async_block_till_done()


async def test_entities(hass, pod_point):
    entry = await set_up(hass)

    # Without a car connected, an unknown state here would be a reply we cannot read
    unknown = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(er.async_get(hass), "test")
        if state(hass, entity.entity_id) in ("unknown", "unavailable")
    }
    assert unknown == {
        "sensor.psl_123456_boost_end_time",
        # Always on has no end
        "sensor.psl_123456_charging_available_to",
    }

    assert state(hass, SMART) == "off"
    assert state(hass, MODE) == "always_on"
    assert state(hass, "sensor.psl_123456_status") == "available"
    assert state(hass, "binary_sensor.psl_123456_cloud_connection") == "on"
    # A setup of an account with one page of charges
    assert len(pod_point.requests) <= 12

    found = await async_get_config_entry_diagnostics(hass, entry)
    diagnostics = json.dumps(found, default=str)
    for personal in ("jane@", "PSL-123456", "198765"):
        assert personal not in diagnostics


async def test_charges(hass, pod_point):
    """Of the five, one was away from home, one had no cost and two used no energy"""
    await set_up(hass)

    assert float(state(hass, "sensor.psl_123456_total_energy")) == 6
    assert float(state(hass, "sensor.psl_123456_total_cost")) == 2.04
    # Two hours for each of the two which have a charging time
    assert float(state(hass, "sensor.psl_123456_total_charging_time")) == 4 * 3600
    assert float(state(hass, "sensor.psl_123456_last_completed_charge_cost")) == 1


async def test_updates(hass, pod_point):
    signal = "sensor.psl_123456_signal_strength"
    # Both sensors are off by default
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default", True
    ):
        entry = await set_up(hass)
    assert state(hass, signal) == "-47"

    # It is a decibel weaker in the reply for the next mode
    pod_point.requested_at = None
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, signal) == "-48"
    assert state(hass, "sensor.psl_123456_last_message_received").startswith("2026-01")


async def test_commands(hass, pod_point):
    """The steps, and the states after each, of a run on the real charger"""
    await set_up(hass)
    device = er.async_get(hass).async_get(SMART).device_id

    def states():
        return (
            state(hass, SMART),
            state(hass, MODE),
            state(hass, "sensor.psl_123456_charge_mode"),
            state(hass, "binary_sensor.psl_123456_charging_available"),
            state(hass, "sensor.psl_123456_boost_end_time") != "unknown",
        )

    async def choose(option):
        await call(hass, "select", "select_option", entity_id=MODE, option=option)

    assert states() == ("off", "always_on", "Manual", "on", False)

    await call(hass, "switch", "turn_on", entity_id=SMART)
    assert states() == ("on", "unavailable", "Smart", "unknown", False)

    await call(hass, "switch", "turn_off", entity_id=SMART)
    assert states() == ("off", "scheduled", "Scheduled", "on", False)

    await choose("always_on")
    assert states() == ("off", "always_on", "Manual", "on", False)

    await choose("scheduled")
    assert states() == ("off", "scheduled", "Scheduled", "on", False)

    await call(hass, DOMAIN, "charge_now", device_id=device, minutes=15)
    assert states() == ("off", "scheduled", "Override", "on", True)

    await call(hass, DOMAIN, "stop_charge_now", device_id=device)
    assert states() == ("off", "scheduled", "Scheduled", "on", False)

    await choose("always_on")
    # Already off, which Pod Point answer with a 400
    await call(hass, "switch", "turn_off", entity_id=SMART)
    assert states() == ("off", "always_on", "Manual", "on", False)


async def test_values(hass, pod_point):
    """The value of every sensor, as a wrong one can still look reasonable"""
    await hass.config.async_set_time_zone("Europe/London")
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default", True
    ):
        await set_up(hass)

    for entity, value in {
        "binary_sensor.psl_123456_cable_connected": "off",
        "binary_sensor.psl_123456_charging_available": "on",
        "binary_sensor.psl_123456_cloud_connection": "on",
        "sensor.pod_point_balance": "0.12",
        "sensor.psl_123456_boost_end_time": "unknown",
        "sensor.psl_123456_charge_mode": "Manual",
        "sensor.psl_123456_charge_schedule": "Off",
        "sensor.psl_123456_current_session_energy": "0.0",
        "sensor.psl_123456_last_completed_charge_cost": "1.0",
        "sensor.psl_123456_signal_strength": "-47",
        "sensor.psl_123456_status": "available",
        "sensor.psl_123456_total_charging_time": "14400",
        "sensor.psl_123456_total_cost": "2.04",
        "sensor.psl_123456_total_energy": "6.0",
        "sensor.psl_123456_vehicle_battery": "12",
        "sensor.psl_123456_vehicle_charge_limit": "12",
    }.items():
        assert state(hass, entity) == value, entity

    attributes = hass.states.get(
        "binary_sensor.psl_123456_charging_available"
    ).attributes
    assert attributes["charger_offering_energy"] is True
    assert attributes["charger_reason"] == "CHARGE_NOW"


async def test_vehicle_linked_later(hass, pod_point):
    """The vehicle can be linked in the app, or unlinked, at any time"""
    battery = "sensor.psl_123456_vehicle_battery"
    link = {"isPrimary": True, "vehicle": {"chargeState": {"batteryLevelPercent": 55}}}
    api = "podpointclient.client.PodPointClient.async_get_smart_charging"
    with patch(api, return_value=SmartCharging({"status": "INACTIVE"})) as smart:
        entry = await set_up(hass)
        assert hass.states.get(battery) is None

        for reply, value in (
            (SmartCharging({"status": "INACTIVE", "vehicleLinks": [link]}), "55"),
            # Replies without smart charging, or vehicles, say nothing about the vehicle
            (None, "55"),
            (SmartCharging({"status": "INACTIVE"}), "55"),
            (SmartCharging({"status": "INACTIVE", "vehicleLinks": []}), "unknown"),
        ):
            smart.return_value = reply
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(battery).state == value
            assert "battery" != hass.states.get(battery).attributes.get("device_class")


async def test_connected_car(hass, pod_point):
    """The states of a real car, in every mode the charger was put into"""
    entry = await set_up(hass)
    seen = []
    for pod_point.car, pod_point.car_kwh, pod_point.unplugged in (
        (None, 0, False),
        ("SUSPENDED_EV", 0, False),
        ("CHARGING", 0.2, False),
        ("SUSPENDED_EV", 0.3, False),
        (None, 0.3, True),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        seen.append(
            (
                state(hass, "binary_sensor.psl_123456_cable_connected"),
                state(hass, "sensor.psl_123456_status"),
                # An open charge is not a completed one
                state(hass, "sensor.psl_123456_last_completed_charge_cost"),
                state(hass, "sensor.psl_123456_total_charging_time"),
                state(hass, "sensor.psl_123456_current_session_energy"),
                state(hass, "sensor.psl_123456_total_energy"),
            )
        )
    done = ("1.0", "14400", "0.0", "6.0")
    assert seen == [
        ("off", "available", *done),
        ("on", "suspended-ev", *done),
        # Counted while it charges, and kept once the car is full
        ("on", "charging", "1.0", "14400", "0.2", "6.2"),
        ("on", "suspended-ev", "1.0", "14400", "0.3", "6.3"),
        # Pod Point fill in the cost and charging time once it is unplugged
        ("off", "available", "0.11", "15162", "0.0", "6.3"),
    ]

    pod_point.car, pod_point.unplugged = "CHARGING", False
    for change in ({"smart": True, "requested_at": None}, {"smart": False}):
        vars(pod_point).update(change)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, "sensor.psl_123456_status") == "charging"
        assert state(hass, "binary_sensor.psl_123456_charging_available") == "on"


async def test_vehicle_reading_has_its_own_time(hass, pod_point):
    await set_up(hass)
    battery = hass.states.get("sensor.psl_123456_vehicle_battery")
    assert battery.attributes["reported_at"] == "2026-01-02T03:04:05+00:00"
