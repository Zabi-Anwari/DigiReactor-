"""Simulated plant: sends the days of Hainan as hourly MQTT messages. It has two modes.

REPLAY, the default, shows how good the forecasts are on real gas.

Real       daily gas, purified gas and feed (the day's gas is spread over 24 hours and
           still adds up to the real daily total). "source": "replay"
Simulated  pH and acids, because the plant data has none. They come from the simulated
           digester (digester.py), which gets the same real feed. "source": "simulated"
Assumed    temperature, 36.5 C with small changes. "source": "assumed"

The feed is history, so the advice of the service changes nothing here.

CONTROL (--control) closes the loop. The simulated digester is fed what the feed orders say,
so its gas, pH and acids are the result of the advice. Everything is simulated, the temperature
is assumed. It starts with the average feed of the last 7 days and keeps the last order until
a new one comes.

    biogas/hainan/orders/feed    {"id": "...", "time": "...", "automatic": false,
                                  "days": {"2016-04-01": {"cassava": 2.0}}}
    biogas/hainan/orders/reply   {"id": "...", "accepted": true}
    biogas/hainan/orders/alive   {"time": "...", "automatic": false}   the backend sends the
                                  plant time back, so the plant knows that it is being watched
    biogas/hainan/orders/state   {"alone": false}

The plant protects itself when the connection is lost. If for more than one day no sign of life
comes, or no order although automatic control is on, it is `alone` and feeds half of its last
order, until it gets a new one.

The feed plan sent every morning is what the plant will feed in the next 28 days: the real
amounts in replay, the orders known so far in control.
The live demo moves all dates by the same number of whole days, so that the run ends today. Then
the simulated digester follows the clock of this computer, hour by hour.
--faults adds sensor problems on fixed days, to show how the service copes. When the bacteria
get sick, pH and acids react, but the gas stays the real gas of those days.
--heater-fault switches the heater off for the last two days of the catch-up and the day after,
to show the heating recommendation. The digester cools and its bacteria slow down.
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import pandas as pd
import paho.mqtt.client as mqtt

from biogas import closed_loop, data
from biogas import settings as cfg
from biogas.forecaster import prepare
from biogas.live.messages import parse, topic

PLAN_DAYS = max(cfg.HORIZONS)
SICK = 0.2  # growth of the methane formers when they are sick, 1 is normal
SICK_LONGER = range(75, 105)  # in control mode, long enough to lose a digester that is fed as usual
LINK_DAYS = 1  # the last order counts this long without a sign of life
# ASSUMPTION, from simulated digesters (docs/industrial_plan.md, 5.3): with half the feed no sick
# digester died in 30 days without control, with the full feed all of them did.
ALONE_SHARE = 0.5
FAULTS = {
    "gas meter silent for 5 hours": range(20, 21),
    "gas meter silent for 3 days": range(40, 43),
    "pH sensor stuck at 14": range(60, 61),
    "bacteria get sick": range(75, 85),
    "no new feed plan for 10 days": range(95, 105),
    "broken messages": range(110, 111),
}
CONTROL_FAULTS = FAULTS | {"bacteria get sick": SICK_LONGER}
STUCK = "pH and acid sensors repeat their last value"  # only with --stuck-sensors
NO_ORDERS = range(22, 29)  # days on which no order reaches the plant, only with --lost-orders
HEATER = "heater fails"  # only with --heater-fault
AMBIENT_C = 20.0  # ASSUMPTION: a digester without heat cools toward this, about 1.5 C a day at first
COOLING = 0.004  # per hour, ASSUMPTION
HEATING_PER_HOUR = 1.0 / 24  # ASSUMPTION: the heater warms by at most 1 C a day


class Tank:
    """The simulated digester behind the sensors, and what it is fed: history or orders."""

    def __init__(self, table, feeds, first: pd.Timestamp, controlled=False):
        self.controlled = controlled
        self.real_feed = prepare(table, feeds)[feeds]
        self.temperature = closed_loop.NORMAL_TEMP
        # It has already run on the real feed of all earlier days.
        before = self.real_feed[self.real_feed.index < first]
        _, self.digester = closed_loop.run_plant(closed_loop.hainan_plant(), before)
        self.usual = before.iloc[-7:].mean().to_dict()
        self.most = before.sum(axis=1).max()  # tonnes on the largest day so far
        self.orders = {}  # tonnes of each feed by date
        self.shown = {}  # last value of each safety sensor, which a stuck sensor repeats
        self.newest = None  # first day of the newest order
        self.automatic = False  # somebody sends an order every day
        self.heard = first  # plant time in the last sign of life
        self.patient = True  # wait a moment for a late order or sign of life
        self.alone = False  # no contact: feed less until the next order
        self.cut = False  # fault: nothing arrives here

    def take(self, payload: bytes) -> dict:
        """Check a feed order like every other message, follow it, and answer."""
        number = None
        try:
            body = json.loads(payload)
            number = body["id"]
            days = parse(topic("hainan", "feed_plan"), payload).days
        except (ValueError, KeyError, TypeError) as reason:
            return {"id": number, "accepted": False, "reason": str(reason)}
        # The days before the order keep what they had.
        if max(sum(feed.values()) for feed in days.values()) > self.most:
            return {"id": number, "accepted": False, "reason": "more feed than this plant ever got in one day"}
        first = min(days)
        if self.newest and first < self.newest:
            return {"id": number, "accepted": False, "reason": "a newer order is already here"}
        self.orders = {d: feed for d, feed in self.orders.items() if d < first} | days
        self.newest, self.automatic = first, body.get("automatic") is True
        self.patient, self.alone = True, False
        return {"id": number, "accepted": True}

    def sign_of_life(self, payload: bytes):
        try:
            body = json.loads(payload)
            self.heard = max(self.heard, pd.Timestamp(body["time"]).tz_localize(None))
            self.automatic = body.get("automatic") is True
        except (ValueError, KeyError, TypeError):
            return  # a message that cannot be read is no sign of life
        self.patient = True

    def _orders_since(self, day: pd.Timestamp) -> bool:
        return not self.automatic or (self.newest is not None and self.newest >= day.date())

    def begin_day(self, day: pd.Timestamp, seconds=10.0):
        """Wait for the order of this day if one should come, and notice a lost connection.

        The past days run much faster than real days, so a slow computer gets more time.
        """
        if not self.controlled:
            return
        yesterday = day - pd.Timedelta(days=LINK_DAYS)
        end = time.monotonic() + seconds
        while self.patient and not (self._orders_since(day) and self.heard >= yesterday):
            if time.monotonic() > end:
                self.patient = False  # nobody sends any more, so do not wait every day
            time.sleep(0.02)
        if self.heard < yesterday or not self._orders_since(yesterday):
            self.alone = True

    def feed_on(self, day: pd.Timestamp) -> dict:
        if not self.controlled:
            return self.real_feed.loc[day].to_dict()
        orders = self.orders  # a new order may arrive meanwhile
        known = [d for d in orders if d <= day.date()]
        feed = orders[max(known)] if known else self.usual
        return {name: tonnes * ALONE_SHARE for name, tonnes in feed.items()} if self.alone else feed

    def hour(self, day: pd.Timestamp, rng, sick: bool, strength=1.0, heated=True) -> float:
        """Run one hour and return the gas in m3."""
        if heated:
            step = 0.1 * (closed_loop.NORMAL_TEMP - self.temperature)
            step = float(np.clip(step, -HEATING_PER_HOUR, HEATING_PER_HOUR))
        else:
            step = COOLING * (AMBIENT_C - self.temperature)
        self.temperature += step + rng.normal(0, 0.05)
        return self.digester.day(self.feed_on(day), self.temperature, SICK if sick else 1.0, strength, hours=1)


def faults_on(number: int, controlled: bool, stuck=False) -> set[str]:
    """The faults of --faults on this day. Sensors get stuck two days before the bacteria get sick."""
    active = {name for name, days in (CONTROL_FAULTS if controlled else FAULTS).items() if number in days}
    return active | {STUCK} if stuck and number >= SICK_LONGER.start - 2 else active


def day_messages(table, feeds, day: pd.Timestamp, number: int, rng, tank: Tank, faults: bool, plans: bool,
                 stuck=False, heater_off=range(0)):
    """All messages of one day, in order, as (sensor, payload)."""
    active = faults_on(number, tank.controlled, stuck) if faults else set()
    if number in heater_off:
        active.add(HEATER)
    row = {"status": "ok"} if tank.controlled else table.loc[day]
    mark = "simulated" if tank.controlled else "replay"
    purified = tank.digester.plant.methane_share / cfg.BIOCNG_PURITY
    strength = rng.lognormal(0, 0.1) if tank.controlled else 1.0  # no two deliveries are equal
    shape = rng.normal(1, 0.05, 24)
    shape /= shape.sum()
    out = []

    def send(sensor, hour, value, source=mark):
        when = day + pd.Timedelta(hours=hour)
        if sensor in ("ph", "vfa_mg_l", "vfa_alkalinity"):
            value = tank.shown.get(sensor, value) if STUCK in active else value
            tank.shown[sensor] = value
        out.append((sensor, {"time": when.isoformat(), "value": value, "source": source}))

    for hour in range(24):
        send("heartbeat", hour, 1)
        silent = "gas meter silent for 3 days" in active or (
            "gas meter silent for 5 hours" in active and 9 <= hour < 14
        )
        made = tank.hour(day, rng, "bacteria get sick" in active, strength, HEATER not in active)
        if tank.controlled:
            gas = made * rng.normal(1, 0.03)
            clean = gas * purified
        else:
            gas, clean = row["gas_m3"] * shape[hour], row["biocng_m3"] * shape[hour]
        if pd.notna(gas) and not silent:
            send("gas_m3", hour, gas)
        if pd.notna(clean) and row["status"] != "no_log":
            send("biocng_m3", hour, clean)
        ph = tank.digester.ph(tank.temperature) + rng.normal(0, 0.03)
        send("temperature_c", hour, round(tank.temperature, 2), "assumed")
        send("ph", hour, 14.5 if "pH sensor stuck at 14" in active else round(ph, 2), "simulated")
        if hour == 6 and plans and "no new feed plan for 10 days" not in active:
            coming = pd.date_range(day + pd.Timedelta(days=1), periods=PLAN_DAYS)
            if not tank.controlled:
                coming = coming[coming.isin(table.index)]
            if len(coming):
                days = {str(d.date()): {f: round(t, 3) for f, t in tank.feed_on(d).items()} for d in coming}
                out.append(("feed_plan", {"time": (day + pd.Timedelta(hours=6)).isoformat(), "days": days}))
        if hour == 8 and row["status"] != "no_log":
            fed = tank.feed_on(day) if tank.controlled else row
            for feed in feeds:
                send(f"feed_{feed}", hour, fed[feed])
        if hour == 10:
            acids, ratio = tank.digester.acids * 1000, tank.digester.acid_ratio()
            send("vfa_mg_l", hour, round(acids * rng.normal(1, 0.05)), "simulated")
            send("vfa_alkalinity", hour, round(ratio * rng.normal(1, 0.05), 3), "simulated")
    if "broken messages" in active:
        noon = (day + pd.Timedelta(hours=12)).isoformat()
        out += [("gas_m3", {"time": noon, "value": "error"}), ("gas_m3", {"time": noon, "value": -50}),
                ("gas_m3", {"time": "2099-01-01T00:00:00", "value": 300}), ("gas_m3", "garbage"),
                ("temperature_c", {"time": noon, "value": -127}), ("humidity", {"time": noon, "value": 55}),
                out[-1], out[-1]]  # the last real message again, twice
    return out, active


class SimulatedPlant:
    """Sends the past days quickly, then follows the clock of this computer.

    shift   whole days added to every date. 0 keeps the dates of the data.
    """

    def __init__(self, start=None, days=None, faults=False, plans=True, port=1883, report=print,
                 controlled=False, shift=0, stuck=False, lost=False, heater=False):
        self.faults, self.plans, self.report, self.stuck, self.lost = faults, plans, report, stuck, lost
        self.table, self.feeds = data.load("hainan")
        moved = pd.Timedelta(days=shift)
        self.table.index += moved
        first = (pd.Timestamp(start) if start else first_day()) + moved
        self.chosen = self.table.loc[first:].index[:days]
        end = len(self.chosen)
        self.heater_off = range(end - 2, end + 1) if heater else range(0)
        self.rng, self.tank = np.random.default_rng(0), Tank(self.table, self.feeds, first, controlled)
        self.number, self.count, self.announced = 0, 0, set()
        self.waiting, self.minute = [], None  # only used when following the clock
        self.day = first
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="simulated-plant")

        def on_connect(client, *_):
            client.subscribe([(topic("hainan", "orders/feed"), 1), (topic("hainan", "orders/alive"), 1)])
            self.tell_state()

        def on_message(client, _data, message):
            if self.tank.cut:
                return
            if message.topic.endswith("/alive"):
                self.tank.sign_of_life(message.payload)
                return
            client.publish(topic("hainan", "orders/reply"), json.dumps(self.tank.take(message.payload)), qos=1)
            self.tell_state()

        if controlled:
            self.client.on_connect, self.client.on_message = on_connect, on_message
        self.client.connect("127.0.0.1", port)
        self.client.loop_start()

    def publish(self, sensor, payload):
        return self.client.publish(topic("hainan", sensor), json.dumps(payload), qos=1)

    def beat(self, when: pd.Timestamp):
        message = {"time": when.isoformat(), "value": 1, "source": "gateway"}
        self.publish("heartbeat", message).wait_for_publish(30)

    def tell_state(self):
        self.client.publish(topic("hainan", "orders/state"), json.dumps({"alone": self.tank.alone}), qos=1, retain=True)

    def _begin_day(self, day: pd.Timestamp):
        if not self.tank.controlled:
            return
        cut = self.lost and self.number in NO_ORDERS
        if cut and not self.tank.cut:
            self.report(f"{day.date()}  fault: feed orders do not arrive for {len(NO_ORDERS)} days")
        self.tank.cut = cut
        before = self.tank.alone
        self.tank.begin_day(day, 0.5 if self.tank.cut else 10)
        if self.tank.alone and not before:
            self.report(f"{day.date()}  the digester lost contact and feeds {ALONE_SHARE:.0%} until the next order")
            self.tell_state()

    def _next_day(self) -> list:
        """Run the digester for one day and return its messages."""
        messages, active = day_messages(self.table, self.feeds, self.day, self.number, self.rng, self.tank,
                                        self.faults, self.plans, self.stuck, self.heater_off)
        for name in active - self.announced:
            self.report(f"{self.day.date()}  fault: {name}")
        self.announced |= active
        self.day += pd.Timedelta(days=1)
        self.number += 1
        return messages[1:]  # the first heartbeat is out already

    def catch_up(self, seconds_per_day=1.0):
        """Send all chosen days and close the last one. Returns the days."""
        began = time.monotonic()
        for day in self.chosen:
            # Midnight closes the day before. The rest of the day waits, so that there is time for
            # the advice and for the order that follows from it.
            self.beat(day)
            time.sleep(max(seconds_per_day - (time.monotonic() - began), 0))
            self._begin_day(day)
            began = time.monotonic()
            sent = [self.publish(*m) for m in self._next_day()]
            for message in sent:  # the day is complete before the next one starts
                message.wait_for_publish(timeout=30)
            self.count += len(sent) + 1
            if day.day == 1:
                self.report(f"{day.date()}  {self.count} messages sent")
        self.beat(self.day)  # the next heartbeat closes the last day
        self.report(f"past days finished: {len(self.chosen)} days, {self.count + 1} messages")
        return self.chosen

    def follow_clock(self, now: pd.Timestamp):
        """Send everything that is due by now. Call it again and again.

        Only the simulated digester can go on. A replay ends with the last day of the data.
        """
        if not self.tank.controlled:
            return
        while True:
            while self.waiting and pd.Timestamp(self.waiting[0][1]["time"]) <= now:
                self.publish(*self.waiting.pop(0))
            if self.waiting or self.day > now:
                break
            self.beat(self.day)
            self._begin_day(self.day)
            # An order that comes during the day counts from the next midnight.
            self.waiting = self._next_day()
        if now.floor("min") != self.minute:
            self.minute = now.floor("min")
            self.beat(self.minute)

    def close(self):
        self.client.disconnect()
        self.client.loop_stop()


def first_day() -> pd.Timestamp:
    """The first day the replay models have not seen."""
    return pd.Timestamp(cfg.REPLAY_UNTIL) + pd.Timedelta(days=1)


def shift_to(today: pd.Timestamp, days=None) -> int:
    """Whole days to add, so that the run ends at the start of `today`."""
    chosen = data.load("hainan")[0].loc[first_day():].index[:days]
    return (today.normalize() - chosen[-1]).days - 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--start", help="first day, default 2016-04-01")
    parser.add_argument("--days", type=int, help="number of days, default all until 2016-08-31")
    parser.add_argument("--seconds-per-day", type=float, default=1.0)
    parser.add_argument("--faults", action="store_true", help="add sensor problems")
    parser.add_argument("--stuck-sensors", action="store_true",
                        help="with --faults: pH and acid sensors are stuck when the bacteria get sick")
    parser.add_argument("--lost-orders", action="store_true",
                        help="with --control: no order arrives for a week")
    parser.add_argument("--heater-fault", action="store_true", help="the heater fails at the end")
    parser.add_argument("--no-plan", action="store_true", help="do not send a feed plan")
    parser.add_argument("--control", action="store_true", help="feed the digester what the feed orders say")
    parser.add_argument("--port", type=int, default=1883)
    a = parser.parse_args()
    plant = SimulatedPlant(a.start, a.days, a.faults, not a.no_plan, a.port, controlled=a.control,
                           stuck=a.stuck_sensors, lost=a.lost_orders, heater=a.heater_fault)
    plant.catch_up(a.seconds_per_day)
    plant.close()
