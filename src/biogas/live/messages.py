"""Sensor messages: which topics exist and which values are believable.

Topic     biogas/<plant>/<sensor>
Payload   {"time": "2016-04-01T05:00:00", "value": 312.5, "source": "replay"}
          time is plant time. An hourly amount covers the hour that starts at `time`.

Feed plan topic  biogas/<plant>/feed_plan
Payload          {"time": "...", "days": {"2016-04-02": {"pig_manure": 12.0, ...}, ...}}

Heartbeat topic  biogas/<plant>/heartbeat
          The gateway sends it every minute, also when nothing is new. Only the heartbeat moves
          plant time, and when it stays away the feed is not raised any more.

A message is never trusted: anything unreadable, unknown or impossible is turned down
with a reason and cannot reach the model.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime

from ..control import PLAUSIBLE
from ..data import HAINAN_FEEDS

FEEDS = list(HAINAN_FEEDS)
MAX_FEED = 250.0  # t in one message. The largest real day is 170 t.
MAX_HOURLY_GAS = 2000.0  # m3. The largest real day is 23,126 m3, or 964 m3 per hour.

# sensor: (unit, lowest, highest believable value)
SENSORS = {
    "gas_m3": ("m3 in one hour", 0.0, MAX_HOURLY_GAS),
    "biocng_m3": ("m3 in one hour", 0.0, MAX_HOURLY_GAS),
    "temperature_c": ("C", *PLAUSIBLE["temperature_c"]),
    "ph": ("pH", *PLAUSIBLE["ph"]),
    "vfa_mg_l": ("mg/L", *PLAUSIBLE["vfa_mg_l"]),
    "vfa_alkalinity": ("ratio", *PLAUSIBLE["vfa_alkalinity"]),
    **{f"feed_{name}": ("t", 0.0, MAX_FEED) for name in FEEDS},
    "heartbeat": ("", 0.0, 1.0),
}


class BadMessage(ValueError):
    """The message cannot be used. The text says why, without the value itself, so that
    equal faults can be counted together."""


@dataclass(frozen=True)
class Measurement:
    sensor: str
    time: datetime
    value: float
    source: str


@dataclass(frozen=True)
class FeedPlan:
    time: datetime
    days: dict[date, dict[str, float]]


def topic(plant: str, sensor: str) -> str:
    return f"biogas/{plant}/{sensor}"


def _number(value, low, high) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BadMessage("not a number")
    if not low <= value <= high:
        raise BadMessage(f"outside {low:g} to {high:g}")
    return float(value)


def _time(value) -> datetime:
    try:
        time = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise BadMessage("time is not valid") from None
    return time.replace(tzinfo=None)


def sensor_of(topic_name: str) -> str:
    return topic_name.rsplit("/", 1)[-1][:40]


def parse(topic_name: str, payload: bytes) -> Measurement | FeedPlan:
    sensor = sensor_of(topic_name)
    if sensor not in SENSORS and sensor != "feed_plan":
        raise BadMessage("unknown sensor, not used by the model")
    try:
        body = json.loads(payload)
    except ValueError:
        raise BadMessage("not JSON") from None
    if not isinstance(body, dict):
        raise BadMessage("not a JSON object")
    time = _time(body.get("time"))
    if sensor == "feed_plan":
        return FeedPlan(time, _plan_days(body.get("days")))
    _, low, high = SENSORS[sensor]
    value = _number(body.get("value"), low, high)
    return Measurement(sensor, time, value, str(body.get("source", "unknown"))[:40])


def _plan_days(days) -> dict[date, dict[str, float]]:
    if not isinstance(days, dict) or not days:
        raise BadMessage("no days in the plan")
    out = {}
    for day, amounts in days.items():
        if not isinstance(amounts, dict) or set(amounts) - set(FEEDS):
            raise BadMessage(f"only these feeds are known: {', '.join(FEEDS)}")
        row = {f: _number(amounts.get(f, 0.0), 0.0, MAX_FEED) for f in FEEDS}
        out[_time(day).date()] = row
    return out
