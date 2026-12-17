"""Can wrong or false messages mislead the system? Runs the project's own code with a database in memory.
(plan, problems 5 to 8 and section 5.4)

    python docs/audit/fake_messages.py          less than a minute
"""
import json
import sys
import warnings
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
warnings.filterwarnings("ignore")
import pandas as pd

import replay_sensors
from biogas import bundles, data
from biogas.live.messages import parse
from biogas.live.plant import LivePlant
from biogas.live.store import Store

START = datetime(2016, 4, 1)
models = bundles.load_all("replay")
table, feeds = data.load("hainan")


def new_plant() -> LivePlant:
    store = Store(":memory:")
    store.load_history(table[:"2016-03-31"])
    return LivePlant(store, models)


def send(plant, sensor, when, value):
    plant.receive(f"biogas/hainan/{sensor}", json.dumps({"time": when.isoformat(), "value": value}).encode())


def run_days(plant, first, count, acid_ratio=0.1):
    for hour in range(24 * count):
        when = first + timedelta(hours=hour)
        for sensor, value in (("heartbeat", 1), ("gas_m3", 350), ("ph", 7.4), ("temperature_c", 36.5)):
            send(plant, sensor, when, value)
        if when.hour == 10 and acid_ratio is not None:
            send(plant, "vfa_alkalinity", when, acid_ratio)


def state(plant) -> str:
    status = plant.status()
    return f"{status['safety_level']:7s} plant time {status['plant_time']}  {'; '.join(status['reasons'])}"


print("False acid values during a real stop alarm (acid ratio 0.70)")
plant = new_plant()
run_days(plant, START, 2)
run_days(plant, START + timedelta(days=2), 3, acid_ratio=0.70)
print("  before          ", state(plant))
for number in (1, 2, 3):
    send(plant, "vfa_alkalinity", plant.now - timedelta(minutes=number), 0.1)
    print(f"  {number} false value(s)", state(plant))

print("\nOne false heartbeat 31 days ahead")
plant = new_plant()
run_days(plant, START, 5)
print("  before          ", state(plant))
send(plant, "heartbeat", plant.now + timedelta(days=31), 1)
print("  after it        ", state(plant))
run_days(plant, START + timedelta(days=5), 3)
print("  3 good days more", state(plant))

print("\nThe gateway goes silent: this stays on the screen for ever")
plant = new_plant()
run_days(plant, START, 5)
print("  ", state(plant), "| age of the pH value:", plant.status()["sensors"]["ph"]["age_hours"], "hours")

print("\nHealthy plant, acid samples at 10 o'clock: level at the end of each of 28 days")
for every in (1, 2, 3, 7):
    plant, levels = new_plant(), []
    for day in range(28):
        run_days(plant, START + timedelta(days=day), 1, acid_ratio=0.1 if day % every == 0 else None)
        levels.append(plant.status()["safety_level"])
    print(f"  sample every {every} day(s): {levels.count('hold')} days on hold, {levels.count('normal')} normal")

print("\nTime with a time zone, as the model service reads it")
for text in ("2016-04-01T05:00:00", "2016-04-01T05:00:00Z", "2016-04-01T05:00:00+08:00"):
    print(f"  {text:27s}", parse("biogas/hainan/ph", json.dumps({"time": text, "value": 7.4}).encode()).time)

print("\nA gas meter that sends every minute, 6 m3 each time, 8,640 m3 a day")
plant = new_plant()
for minute in range(24 * 60 + 1):
    if minute % 60 == 0:
        send(plant, "heartbeat", START + timedelta(minutes=minute), 1)
    if minute < 24 * 60:
        send(plant, "gas_m3", START + timedelta(minutes=minute), 6.0)
print(f"  in the database: {plant.store.days(1)['gas_m3'].iloc[-1]:.0f} m3")

print("\nA feed order without any name")
tank = replay_sensors.Tank(table, feeds, pd.Timestamp(START), controlled=True)
usual = sum(tank.usual.values())
for when, tonnes in (("2016-04-01T00:00:00", tank.most * 0.999), ("1999-01-01T00:00:00", 0.0)):
    day = {feed: round(share / usual * tonnes, 3) for feed, share in tank.usual.items()}
    order = {"id": "x", "time": when, "days": {str((START + timedelta(days=d)).date()): day for d in range(7)}}
    print(f"  usual {usual:.0f} t a day, ordered {tonnes:.0f} t, dated {when[:4]}:", tank.take(json.dumps(order).encode()))
