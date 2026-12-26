"""A Pod Home charger which answers as Pod Point did on 2026-12-25 and 26.

recorded_pod_home.json holds real replies, with every personal value replaced. Unlike
hand written fixtures, a test which uses these fails if the code expects something
which Pod Point do not send. Only the times of overrides are filled in, as they depend
on when a test runs.
"""

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

DIRECTORY = Path(__file__).parent
FILE = "recorded_pod_home.json"
PATH = next(p for p in (DIRECTORY / FILE, DIRECTORY / "fixtures" / FILE) if p.exists())
REPLIES = json.loads(PATH.read_text(encoding="utf8"))


def reply(name):
    """One recorded reply: its status, content type and body"""
    return copy.deepcopy(REPLIES[name])


def _stamp(moment):
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class RecordedPodPoint:
    """Changes mode with each command, as the real charger did"""

    def __init__(self):
        self.smart = False
        self.requested_at = datetime.now(timezone.utc) - timedelta(hours=1)
        self.ends_at = None  # With requested_at, None means Always on
        self.requests = []
        # What the connector reported: SUSPENDED_EV when just plugged in, or once the car
        # is full, and CHARGING in between. The status of the pod was charging for both
        self.car = None
        self.car_kwh = 0
        # Whether the car has been unplugged since, which is when its charge is completed
        self.unplugged = False

    @property
    def mode(self):
        """The name which replies were recorded under"""
        if self.requested_at is not None:
            return "always on" if self.ends_at is None else "boost"
        return "smart on" if self.smart else "scheduled"

    def handle(self, method, path, sent=None):
        """The reply to a request, which can change the mode"""
        self.requests.append((method, path))
        name = path.rsplit("/", 1)[-1]
        # Tests pass a real unit id or PSL number, so only these are told apart
        if "/delegated-controls/" in path:
            return self._smart_charging(method, sent)
        if name == "charge-overrides":
            return self._charger_overrides(method, sent)
        if name == "charge-override":
            return self._unit_override(method, sent)
        if name == "pods":
            answer = reply("pods")
            pod = answer["body"]["pods"][0]
            pod["charge_override"] = self._override()
            if self.car:
                pod["statuses"][0].update(
                    id=2, name="Charging", key_name="charging", label="Charging"
                )
            return answer
        answer = reply(
            {
                "verifyPassword": "sign_in",
                "token": "refresh",
                "sessions": "session",
                "auth": "user",
                "charges": "charges",
                "firmware": "firmware",
                "manual-schedules": "manual schedules",
                "connectivity-status": f"connectivity {self.mode}",
            }[name]
        )
        if self.car and name == "connectivity-status":
            answer["body"]["evses"][0]["connectors"][0]["chargingState"] = self.car
        if (self.car or self.unplugged) and name == "charges":
            answer["body"]["charges"].insert(0, self._newest_charge())
        return answer

    def _newest_charge(self):
        """The same charge throughout. Its start moved to when power began to flow, and
        it has no duration or cost while the car is connected"""
        charge = reply("charges")["body"]["charges"][0]
        started = datetime.now(timezone.utc) - timedelta(
            minutes=3 if self.car_kwh else 5
        )
        charge.update(id=106, starts_at=started.isoformat(timespec="seconds"))
        charge.update(ends_at=None, kwh_used=self.car_kwh)
        charge.update(duration=0, energy_cost=0)
        charge["charging_duration"] = {"raw": None, "formatted": None}
        if self.unplugged:
            ended = datetime.now(timezone.utc).isoformat(timespec="seconds")
            charge.update(ends_at=ended, duration=44, energy_cost=11)
            minutes = [{"unit": "minutes", "value": "12"}]
            charge["charging_duration"] = {"raw": 762, "formatted": minutes}
        return charge

    def _override(self):
        if self.requested_at is None:
            return None
        return {
            "ppid": "PSL-123456",
            "requested_at": _stamp(self.requested_at),
            "received_at": _stamp(self.requested_at),
            "ends_at": _stamp(self.ends_at),
        }

    def _smart_charging(self, method, sent):
        if method == "GET":
            answer = reply("smart ACTIVE" if self.smart else "smart INACTIVE")
            if self.car:
                link = answer["body"]["vehicleLinks"][0]
                link["isPluggedInToThisCharger"] = True
                link["vehicle"]["chargeState"].update(
                    isPluggedIn=True,
                    isCharging=True,
                    isFullyCharged=False,
                    powerDeliveryState="PLUGGED_IN:CHARGING",
                )
            return answer
        wanted = sent["status"] == "ACTIVE"
        if wanted == self.smart:
            return reply("set smart unchanged")
        # Either way ends every override, including Always on
        self.smart, self.requested_at, self.ends_at = wanted, None, None
        return reply("set smart")

    def _charger_overrides(self, method, sent):
        if method == "DELETE":
            self.requested_at = self.ends_at = None
            return reply("set scheduled")
        if method == "POST":
            self.requested_at = datetime.fromisoformat(sent["requestedAt"])
            ends_at = sent.get("endAt")
            self.ends_at = ends_at and datetime.fromisoformat(ends_at)
        answer = reply("set always on")
        current = answer["body"][0]
        if self.requested_at is None:
            current = None
        else:
            current["requestedAt"] = current["receivedAt"] = _stamp(self.requested_at)
            if self.ends_at is not None:
                current["endAt"] = _stamp(self.ends_at)
        if method == "GET":
            # Every override there has been is listed, deleted ones too
            answer = reply("overrides")
            if current is not None:
                answer["body"].append(current)
        return answer

    def _unit_override(self, method, sent):
        if method == "DELETE":
            self.requested_at = self.ends_at = None
            return reply("stop boost")
        if method == "PUT":
            self.requested_at = datetime.fromisoformat(sent["requested_at"])
            self.ends_at = datetime.fromisoformat(sent["ends_at"])
        answer = reply("set boost" if method == "PUT" else "legacy override")
        answer["body"] = self._override()
        return answer
