"""SIMULATED. What should the plant feed when no order arrives from day 40 on? (plan, section 5.3)

    python docs/audit/link_lost.py          about 4 minutes
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import pandas as pd
from joblib import Parallel, delayed

from biogas import bundles
from biogas import closed_loop as loop
from stuck_sensors import DIGESTERS

LOST = 40  # first day without an order
SITUATIONS = {"bacteria sick": "bacteria badly hurt", "healthy": "normal"}


class LinkLost:
    """The plant keeps its last feed for `wait` days and then feeds a share of it."""

    def __init__(self, controller, share, back, wait):
        self.controller, self.share, self.back, self.wait = controller, share, back, wait
        self.day, self.before = 0, None

    def __call__(self, history, reading, target):
        day, self.day = self.day, self.day + 1
        if LOST <= day < self.back:
            return self.before * (1.0 if day - LOST < self.wait else self.share)
        self.before = self.controller(history, reading, target)
        return self.before


def one(seed, situation, share, wait, days) -> dict:
    bundle = bundles.load_all("replay")[7]
    plant = loop.hainan_plant()
    feeds, start = list(plant.solids), loop.prepare_start(plant, seed)
    controller = LinkLost(loop.SimpleRule(feeds, bundle.max_tonnes_day), share, LOST + days, wait)
    result = loop.run(start, loop.SITUATIONS[SITUATIONS[situation]], controller, feeds)
    dead, end = result["ph"].min() < 6, result["gas"].iloc[-14:].mean() / start.gas
    return {"digester": situation, "days lost": days, "wait": wait, "share": share, "dead": dead,
            "gas while lost": result["gas"].iloc[LOST:LOST + days].mean() / start.gas,
            "gas of the living, last 2 weeks": None if dead else end}


if __name__ == "__main__":
    began = time.time()
    jobs = [(seed, situation, share, wait, days) for seed in DIGESTERS for situation in SITUATIONS
            for days, wait in ((30, 1), (30, 3), (7, 1)) for share in (1.0, 0.75, 0.5, 0.25, 0.0)]
    out = pd.DataFrame(Parallel(n_jobs=6)(delayed(one)(*job) for job in jobs))
    out["gas of the living, last 2 weeks"] = out["gas of the living, last 2 weeks"].astype(float)
    print(f"{len(DIGESTERS)} digesters")
    print(out.groupby(["digester", "days lost", "wait", "share"], sort=False).agg(
        {"dead": "sum", "gas while lost": "mean", "gas of the living, last 2 weeks": "mean"}).round(2).to_string())
    print(f"{time.time() - began:.0f} s")
