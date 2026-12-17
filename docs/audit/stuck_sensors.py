"""SIMULATED. Which protection still works when the safety sensors are stuck? (plan, section 5.4)

The bacteria are slowed to 20 % from day 40 on, at once or over 30 days. A stuck sensor repeats its
first value, which is normal, for ever.

A hand sample shows the truth. If it differs clearly from the sensor, the true values are used from
the next day on, because the sensor is repaired or a sample is taken every day. Until then the old
value counts.

    python docs/audit/stuck_sensors.py          all cases, about 15 minutes
"""
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import numpy as np
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles
from biogas import closed_loop as loop
from biogas.forecaster import prepare

DIGESTERS = range(int(os.environ.get("DIGESTERS", 16)))  # a small number makes a quick check
ACIDS = ("vfa_mg_l", "vfa_alkalinity")
BOTH = ("ph", *ACIDS)
STOP_RATIO = 0.65  # an acid ratio that stops the feed under the rules of today

SITUATIONS = {
    "at once": loop.SITUATIONS["bacteria badly hurt"],
    "over 30 days": loop.Situation("", health=lambda day: float(np.interp(day, [40, 70, 90, 91], [1, 0.2, 0.2, 1]))),
}
# name: stuck sensors, stop below this pH, gas check, days between hand samples
CASES = {
    "all sensors true": ((), None, False, None),
    "acids stuck, rules of today": (ACIDS, None, False, None),
    "acids stuck, stop below pH 6.5": (ACIDS, 6.5, False, None),
    "acids stuck, stop below pH 6.8": (ACIDS, 6.8, False, None),
    "acids stuck, stop below pH 7.0": (ACIDS, 7.0, False, None),
    "both stuck, rules of today": (BOTH, None, False, None),
    "both stuck, gas check": (BOTH, None, True, None),
    "both stuck, sample every 2 days": (BOTH, None, False, 2),
    "both stuck, sample every 3 days": (BOTH, None, False, 3),
    "both stuck, sample every 7 days": (BOTH, None, False, 7),
    "both stuck, gas check and sample every 7 days": (BOTH, None, True, 7),
}


class GasCheck:
    """Is there much less gas than the digestion equation expects from the feed?

    index = (gas / expected gas, last 2 days) / (the same, five weeks to one week ago)
    A call begins below `low` and ends after 3 days above `good`.
    """

    def __init__(self, model, low=0.7, good=0.85, days=2):
        self.model, self.low, self.good, self.days = model, low, good, days
        self.usual, self.calling, self.calm = None, False, 0

    def __call__(self, history) -> bool:
        table = prepare(history, self.model.feeds)
        expected = self.model.digestion.simulate(table[self.model.feeds]).to_numpy()
        share = np.where(expected > 200, history["gas_m3"].to_numpy(float) / np.maximum(expected, 1), np.nan)
        if not self.calling and np.isfinite(share[-35:-7]).sum() >= 10:
            self.usual = np.nanmedian(share[-35:-7])
        now = share[-self.days:]
        if self.usual is None or not np.isfinite(now).all():
            return self.calling
        index = now.mean() / self.usual
        if not self.calling:
            self.calling, self.calm = index < self.low, 0
        else:
            self.calm = self.calm + 1 if index > self.good else 0
            self.calling = self.calm < 3
        return self.calling


class Protected:
    """A controller behind sensors that can be stuck, with the protections of the plan."""

    def __init__(self, controller, stuck, ph_stop, gas_check, every, shift):
        self.controller, self.stuck, self.ph_stop = controller, stuck, ph_stop
        self.gas_check, self.every, self.shift = gas_check, every, shift
        self.day, self.first, self.found = 0, None, None

    def __call__(self, history, reading, target):
        day, self.day = self.day, self.day + 1
        self.first = self.first or reading
        seen = reading
        if self.found is None:
            seen = replace(reading, **{name: getattr(self.first, name) for name in self.stuck})
        called = self.gas_check is not None and self.gas_check(history)
        planned = self.every is not None and (day + self.shift) % self.every == 0
        if self.found is None and (called or planned):
            differs = abs(reading.vfa_alkalinity - seen.vfa_alkalinity) > 0.05 or abs(reading.ph - seen.ph) > 0.2
            self.found = day if differs else None
        if self.ph_stop is not None and seen.ph < self.ph_stop:
            seen = replace(seen, vfa_alkalinity=STOP_RATIO)
        return self.controller(history, seen, target)


def make_controller(kind, bundle, feeds):
    return loop.Hybrid(bundle) if kind == "with the model" else loop.SimpleRule(feeds, bundle.max_tonnes_day)


def one(seed, situation, case, kind) -> dict:
    bundle = bundles.load_all("replay")[7]
    plant = loop.hainan_plant()
    feeds, start = list(plant.solids), loop.prepare_start(plant, seed)
    stuck, ph_stop, check, every = CASES[case]
    controller = Protected(make_controller(kind, bundle, feeds), stuck, ph_stop,
                           GasCheck(bundle.models["known"]) if check else None, every, seed)
    result = loop.run(start, SITUATIONS[situation], controller, feeds)
    return {"case": case, "bacteria slowed": situation, "controller": kind, "dead": result["ph"].min() < 6,
            "gas, share of start": result["gas"].mean() / start.gas}


if __name__ == "__main__":
    began = time.time()
    jobs = [(seed, situation, case, kind) for seed in DIGESTERS for situation in SITUATIONS
            for case in CASES for kind in ("simple rule", "with the model")]
    out = pd.DataFrame(Parallel(n_jobs=6)(delayed(one)(*job) for job in jobs))
    keys = ["case", "bacteria slowed", "controller"]
    print(f"Dead digesters of {len(DIGESTERS)}")
    print(out.groupby(keys, sort=False)["dead"].sum().unstack([1, 2]).to_string())
    print("\nGas of the 120 days, share of the start")
    print(out.groupby(keys, sort=False)["gas, share of start"].mean().unstack([1, 2]).round(2).to_string())
    print(f"{time.time() - began:.0f} s")
